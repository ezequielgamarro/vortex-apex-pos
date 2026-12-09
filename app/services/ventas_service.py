"""Servicio de ventas: registro con descuento de stock, anulación y consultas.

No conoce HTTP: ante una regla incumplida lanza los errores de
`app/services/errores.py` y el router (vía `app/main.py`) los traduce.

MULTI-UNIDAD / VENTA POR PESO:
- Productos tipo 'unidad'/'porcion': se venden por `cantidad` (entera).
- Productos tipo 'peso': además aceptan venta por `importe` ($); la cantidad
  física exacta se deriva como `importe / precio_unitario` y se descuenta esa
  fracción del stock.

ATÓMICO: la venta se valida y persiste en una transacción única que se confirma
al final. Ante cualquier fallo (stock insuficiente, importe sin alcance del
stock disponible, producto inexistente) se revierte todo y nada se descuenta.
"""

import uuid
from datetime import date, datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Optional
from uuid import UUID

from sqlalchemy.orm import Session, selectinload

from app.models import (
    Cliente,
    MovimientoCuenta,
    Producto,
    Usuario,
    Venta,
    VentaItem,
    now_utc,
)
from app.schemas.venta import VentaCreate
from app.services.caja_service import caja_abierta_de
from app.services.errores import Conflicto, DatoInvalido, NoEncontrado
from app.services.fechas import fin_dia_utc, inicio_dia_utc
from app.services.texto import ESCAPE_LIKE, escapar_like

# Precisión de la cantidad física que se descuenta de stock en ventas por peso
# (p. ej. 3 decimales de kg). Definida por convención del modelo Numeric(12,3).
_PESO_DECIMALES = 3


def _uuid4_short() -> str:
    """Genera un sufijo corto aleatorio para el folio de venta."""
    return uuid.uuid4().hex[:6].upper()


def _redondear_peso(cantidad: Decimal) -> Decimal:
    """Redondea una cantidad física al número de decimales soportado por stock."""
    q = cantidad.quantize(Decimal(1).scaleb(-_PESO_DECIMALES), rounding=ROUND_HALF_UP)
    return q


def resolver_item(item, producto: Producto) -> dict:
    """Resuelve la cantidad física y el importe bruto de un ítem de venta.

    Retorna:
        cantidad: unidades físicas que se descontarán del stock.
        bruto:    importe bruto a cobrar por el ítem (antes del descuento).

    Lanza DatoInvalido si el request es inconsistente con el tipo de unidad.

    Reglas por tipo de unidad (ver `Producto.TIPOS_UNIDAD`):
      - CONTINUAS ('peso','metros','litros'): admiten cantidad fraccionaria y
        venta por IMPORTE ($); la cantidad física se deriva como imp/precio.
      - 'servicio' (librería: copia/impresión): se cobra por unidad de servicio
        (entero). NO descuenta stock si el producto tiene stock 0 (ilimitado);
        si tiene stock > 0 se comporta como tope (ver registrar_venta).
      - ENTERAS ('unidad','porcion'): excluyente por cantidad entera.
    """
    precio_unitario = Decimal(producto.precio)  # precio oficial de la BD
    if precio_unitario <= 0:
        raise DatoInvalido(f"El producto '{producto.nombre}' no tiene precio válido.")

    tipo = producto.tipo_unidad or "unidad"
    es_continuo = tipo in Producto.TIPOS_UNIDAD_CONTINUOS

    if item.importe is not None:
        # ---- Venta por IMPORTE (solo unidades continuas) --------------------
        if not es_continuo:
            raise DatoInvalido(
                f"El producto '{producto.nombre}' se vende por {tipo}; "
                "no admite el campo 'importe'. Envía 'cantidad'."
            )
        importe = Decimal(item.importe)
        # Fracción de stock equivalente al importe solicitado.
        cantidad = _redondear_peso(importe / precio_unitario)
        if cantidad <= 0:
            raise DatoInvalido(f"Importe demasiado bajo para '{producto.nombre}'.")
        # El bruto a cobrar es el importe acordado por el cliente (exacto).
        return {"cantidad": cantidad, "bruto": importe}

    # ---- Venta por CANTIDAD física -----------------------------------------
    cantidad = Decimal(item.cantidad)
    if cantidad <= 0:
        raise DatoInvalido(f"La cantidad para '{producto.nombre}' debe ser mayor a cero.")
    # Unidades enteras/servicio exigen cantidad entera; las continuas admiten
    # fracciones (p. ej. 1.5 m de cable, 0.75 L de pintura).
    if not es_continuo and cantidad != cantidad.to_integral_value():
        raise DatoInvalido(
            f"El producto '{producto.nombre}' se vende por {tipo} y "
            "la cantidad debe ser un entero."
        )
    return {"cantidad": cantidad, "bruto": cantidad * precio_unitario}


def agrupar_items(items: list) -> list:
    """Junta en una sola línea los ítems repetidos del mismo producto.

    El cajero puede escanear dos veces el mismo artículo: se suman cantidades
    (o importes) y descuentos en vez de rechazar la venta. Una línea por
    cantidad y otra por importe del mismo producto quedan separadas, porque
    se resuelven distinto; el stock se controla sobre la suma de ambas.
    """
    grupos: dict = {}
    for item in items:
        campo = "importe" if item.importe is not None else "cantidad"
        clave = (item.producto_id, campo)
        previo = grupos.get(clave)
        if previo is None:
            grupos[clave] = item
            continue
        grupos[clave] = previo.model_copy(
            update={
                campo: getattr(previo, campo) + getattr(item, campo),
                "descuento": (previo.descuento or 0) + (item.descuento or 0),
            }
        )
    return list(grupos.values())


def registrar_venta(db: Session, usuario_id: int | None, venta: VentaCreate) -> Venta:
    """Crea una venta, valida y descuenta el stock de cada producto vendido.

    - Si un ítem trae `importe`, se valida que el producto sea de unidad
      continua, se deriva la cantidad física y se descuenta la fracción.
    - La operación es atómica (un solo commit / rollback general).
    """
    try:
        # 0) Caja obligatoria: una venta no puede procesarse sin una caja abierta
        #    en el turno actual (evita descuentos de stock/discrepancias de dinero
        #    fuera de un arqueo vigente).
        caja_abierta = caja_abierta_de(db, usuario_id)
        if caja_abierta is None:
            raise DatoInvalido(
                "No tienes una caja abierta. Es obligatorio abrir tu caja "
                "antes de registrar cobros."
            )

        # 1b) Resolver cliente para CC (fiado) si corresponde.
        cliente_destino = (venta.cliente or "").strip() or "Mostrador"
        cliente_fk = None
        if venta.metodo_pago == "cuenta_corriente":
            cliente_fk = (
                db.query(Cliente).filter(Cliente.id == venta.cliente_id).first()
            )
            if cliente_fk is None:
                raise NoEncontrado("Cliente no encontrado para la cuenta corriente.")
            if cliente_fk.activo is False:
                raise DatoInvalido(f"El cliente '{cliente_fk.nombre}' está dado de baja: no se le puede fiar.")
            cliente_destino = cliente_fk.nombre

        # 1a) Validar y resolver TODOS los ítems antes de tocar la BD.
        lineas: list[dict] = []  # ítem + cantidad física + subtotal cobrado
        requerido: dict[UUID, Decimal] = {}  # stock acumulado por producto
        total_venta = Decimal("0")
        servicios_ilimitados: set[UUID] = set()  # productos sin control de stock

        for item in agrupar_items(venta.items):
            producto = (
                db.query(Producto).filter(Producto.id == item.producto_id).first()
            )
            if producto is None:
                raise NoEncontrado(f"Producto {item.producto_id} no encontrado")
            if producto.activo is False:
                raise DatoInvalido(f"El producto '{producto.nombre}' no está activo")

            resuelto = resolver_item(item, producto)
            cantidad = resuelto["cantidad"]
            bruto = resuelto["bruto"]

            # Servicios (librería: copia/impresión) NO controlan stock por
            # defecto: si el producto tiene stock 0 se considera ILIMITADO y no
            # se descuenta inventario. Solo si stock > 0 se aplica como tope
            # (permite, p. ej., limitar copias de un pack pre-vendido).
            es_servicio_ilimitado = (
                producto.tipo_unidad or "unidad"
            ) in Producto.TIPOS_UNIDAD_SERVICIO and Decimal(producto.stock or 0) <= 0

            # Venta por importe/cantidad no puede exceder el stock disponible
            # (salvo servicios ilimitados, que no llevan inventario). Se suma lo
            # pedido en todas las líneas del mismo producto.
            pedido = requerido.get(item.producto_id, Decimal("0")) + cantidad
            requerido[item.producto_id] = pedido
            if not es_servicio_ilimitado and producto.stock < pedido:
                raise DatoInvalido(
                    f"Stock insuficiente para '{producto.nombre}' "
                    f"(disponible: {producto.stock}, requerido: {pedido})."
                )
            if es_servicio_ilimitado:
                servicios_ilimitados.add(item.producto_id)

            descuento_item = Decimal(item.descuento or 0)
            subtotal = bruto - descuento_item
            if subtotal < 0:
                raise DatoInvalido(f"Descuento inválido para el producto '{producto.nombre}'.")

            lineas.append(
                {
                    "item": item,
                    "cantidad": cantidad,
                    "precio": Decimal(producto.precio),
                    "subtotal": subtotal,
                }
            )
            total_venta += subtotal

        # 1c) VALIDACIÓN FINANCIERA (defensa en profundidad, no confiar solo en
        #     el frontend). En pagos en EFECTIVO, el monto abonado por el cliente
        #     (`paga_con`) no puede ser menor al total ni ≤ 0. Se ejecuta ANTES
        #     de tocar stock/BD dentro de la misma transacción.
        #     Se omite cuando el pago no es en efectivo (tarjeta/transferencia/
        #     mixto/CC no requieren un monto físico entregado) o cuando el campo
        #     no se informa (ventas sin captura de efectivo).
        if venta.metodo_pago == "efectivo" and venta.paga_con is not None:
            monto_abonado = Decimal(venta.paga_con)
            if monto_abonado <= 0 or monto_abonado < total_venta:
                raise DatoInvalido("El monto ingresado no puede ser menor al total a pagar.")
            # El vuelto lo calcula el backend: el que manda el cliente se ignora
            # (uno incoherente quedaba guardado e impreso en el ticket).
            vuelto = monto_abonado - total_venta
        else:
            vuelto = venta.vuelto

        # 2) Folio único (timestamp + sufijo aleatorio)
        folio = f"V-{datetime.now().strftime('%Y%m%d%H%M%S')}-{_uuid4_short()}"

        # 3) Cabecera de venta (flush para obtener el id sin commitear).
        venta_nueva = Venta(
            usuario_id=usuario_id,
            folio=folio,
            total=total_venta,
            metodo_pago=venta.metodo_pago,
            cliente=cliente_destino,
            paga_con=venta.paga_con,
            vuelto=vuelto,
        )
        db.add(venta_nueva)
        db.flush()

        # 4) Ítems + descuento de stock dentro de la misma transacción.
        for linea in lineas:
            item = linea["item"]
            db.add(
                VentaItem(
                    venta_id=venta_nueva.id,
                    producto_id=item.producto_id,
                    cantidad=linea["cantidad"],
                    # Precio de lista: en ventas por importe, bruto/cantidad
                    # daba 3,0003. Lo cobrado exacto queda en `subtotal`.
                    precio_unitario=linea["precio"],
                    descuento=Decimal(item.descuento or 0),
                    descuenta_stock=item.producto_id not in servicios_ilimitados,
                    subtotal=linea["subtotal"],
                )
            )
            # Los servicios ilimitados NO descuentan inventario.
            if item.producto_id in servicios_ilimitados:
                continue
            producto = (
                db.query(Producto).filter(Producto.id == item.producto_id).first()
            )
            producto.stock = Decimal(producto.stock) - linea["cantidad"]
            producto.actualizado_en = now_utc()

        # 4b) Cuenta corriente: el total pasa a ser DEUDA del cliente (fiado).
        #     No ingresa dinero físico a la gaveta; se registra como cargo.
        if venta.metodo_pago == "cuenta_corriente" and cliente_fk is not None:
            cliente_fk.saldo_deuda = Decimal(cliente_fk.saldo_deuda or 0) + total_venta
            db.add(
                MovimientoCuenta(
                    cliente_id=cliente_fk.id,
                    tipo="cargo",
                    monto=total_venta,
                    venta_id=venta_nueva.id,
                    concepto=f"Venta a crédito {folio}",
                )
            )

        # 5) Confirmar todo en un único commit (transacción atómica).
        db.commit()
        db.refresh(venta_nueva)
        return venta_nueva
    except Exception:
        db.rollback()
        raise


def listar_ventas(
    db: Session,
    usuario_id: int | None,
    es_admin: bool,
    fecha_desde: Optional[date] = None,
    fecha_hasta: Optional[date] = None,
    cliente: Optional[str] = None,
) -> list[Venta]:
    """Historial de ventas, opcionalmente filtrado por fechas o cliente.

    Un cajero ve solo las ventas que cobró él; el administrador ve todas.
    """
    query = db.query(Venta)
    if not es_admin:
        query = query.filter(Venta.usuario_id == usuario_id)
    if fecha_desde:
        query = query.filter(Venta.fecha >= inicio_dia_utc(fecha_desde))
    if fecha_hasta:
        query = query.filter(Venta.fecha <= fin_dia_utc(fecha_hasta))
    if cliente:
        # % y _ del texto buscado son letras, no comodines.
        query = query.filter(
            Venta.cliente.ilike(f"%{escapar_like(cliente)}%", escape=ESCAPE_LIKE)
        )
    return query.order_by(Venta.fecha.desc()).all()


def obtener_venta(
    db: Session, venta_id: UUID, usuario_id: int | None, es_admin: bool
) -> Venta:
    """Venta por ID. Un cajero solo ve las suyas; si no, NoEncontrado."""
    venta = db.query(Venta).filter(Venta.id == venta_id).first()
    if venta is None or (not es_admin and venta.usuario_id != usuario_id):
        raise NoEncontrado("Venta no encontrada")
    return venta


def listar_ventas_con_items(
    db: Session, usuario_id: int | None, es_admin: bool, limite: int
) -> list[Venta]:
    """Ventas de más reciente a más antigua con sus ítems y productos (tope 1..1000)."""
    limite = max(1, min(limite, 1000))
    # Eager-load por lotes (selectinload) para evitar el N+1 al materializar
    # cada ítem y su producto: se ejecutan 2-3 consultas en total en lugar de
    # una por ítem (~2500) — medido 1.2s -> decenas de ms.
    consulta = db.query(Venta).options(
        selectinload(Venta.items).selectinload(VentaItem.producto)
    )
    if not es_admin:
        consulta = consulta.filter(Venta.usuario_id == usuario_id)
    return consulta.order_by(Venta.fecha.desc()).limit(limite).all()


def obtener_venta_anulable(db: Session, venta_id: UUID) -> Venta:
    """Venta que todavía puede anularse: debe existir y no estar anulada."""
    venta = db.query(Venta).filter(Venta.id == venta_id).first()
    if venta is None:
        raise NoEncontrado("Venta no encontrada")
    if (venta.estado or "activa") == "anulada":
        raise Conflicto("Esta venta ya fue anulada.")
    return venta


def hash_password_de(db: Session, usuario_id: int | None) -> str | None:
    """Hash de la contraseña del usuario, o None si no existe."""
    usuario = db.query(Usuario).filter(Usuario.id == usuario_id).first()
    return usuario.password_hash if usuario else None


def _descuenta_stock(item: VentaItem, producto: Producto) -> bool:
    """Si la venta descontó inventario de este ítem (y la anulación lo devuelve).

    Desde la 1.5.0 lo guarda la venta. En ventas anteriores (NULL) se aplica la
    misma regla que al vender: un servicio con stock 0 es ilimitado y no
    descontó nada.
    """
    if item.descuenta_stock is not None:
        return bool(item.descuenta_stock)
    es_servicio = (producto.tipo_unidad or "unidad") in Producto.TIPOS_UNIDAD_SERVICIO
    return not (es_servicio and Decimal(producto.stock or 0) <= 0)


def anular_venta(db: Session, venta: Venta, anulada_por: str, motivo) -> dict:
    """Anula una venta ACTIVA del turno abierto, revirtiendo todos sus efectos.

    Efectos revertidos (en una única transacción atómica):
      1. Stock: se devuelve la cantidad física exacta de cada ítem.
      2. Cuenta corriente: si fue fiado, se descuenta el cargo del saldo y se
         registra un movimiento compensatorio 'abono' (auditoría).
      3. Caja: la venta sale de los totales por filtro de estado ('anulada'),
         de modo que la gaveta esperada queda consistente sin movimientos extra.

    Reglas:
      - No se permite anular una venta de un turno CERRADO (Conflicto):
        descuadraría un arqueo conciliado. Usar ajuste manual de caja.

    Devuelve `venta`, `stock_devuelto` y `saldo_cc_ajustado`.
    """
    try:
        # La venta debe pertenecer al turno ABIERTO de quien la cobró.
        caja_abierta = caja_abierta_de(db, venta.usuario_id)
        if caja_abierta is None:
            raise Conflicto(
                "Quien cobró esta venta no tiene una caja abierta. Solo "
                "pueden anularse ventas del turno en curso."
            )
        if venta.fecha < caja_abierta.fecha_apertura:
            raise Conflicto(
                "Esta venta pertenece a un turno anterior ya cerrado. Para "
                "corregirla, registra un ajuste manual en la caja actual."
            )

        # 1) Revertir stock ítem por ítem.
        stock_total = Decimal("0")  # unidades devueltas (no ítems)
        for it in venta.items:
            producto = db.query(Producto).filter(Producto.id == it.producto_id).first()
            if producto is None or not _descuenta_stock(it, producto):
                continue
            producto.stock = Decimal(producto.stock or 0) + Decimal(it.cantidad)
            producto.actualizado_en = now_utc()
            stock_total += Decimal(it.cantidad)

        # 2) Revertir saldo de cuenta corriente (si fue fiado).
        saldo_cc_ajustado = None
        if venta.metodo_pago == "cuenta_corriente":
            mov = (
                db.query(MovimientoCuenta)
                .filter(
                    MovimientoCuenta.venta_id == venta.id,
                    MovimientoCuenta.tipo == "cargo",
                )
                .first()
            )
            if mov is not None:
                cliente = db.query(Cliente).filter(Cliente.id == mov.cliente_id).first()
                if cliente is not None:
                    cliente.saldo_deuda = Decimal(cliente.saldo_deuda or 0) - Decimal(
                        mov.monto
                    )
                    # Si ya la había pagado, el cargo anulado queda como
                    # saldo a favor (negativo) en vez de perderse.
                    saldo_cc_ajustado = cliente.saldo_deuda
                    # Movimiento compensatorio (auditoría; no se borra el cargo).
                    db.add(
                        MovimientoCuenta(
                            cliente_id=cliente.id,
                            tipo="abono",
                            monto=Decimal(mov.monto),
                            venta_id=venta.id,
                            concepto=f"Anulación de venta {venta.folio}",
                        )
                    )

        # 3) Marcar la venta como anulada (soft-delete + auditoría).
        venta.estado = "anulada"
        venta.anulada_en = now_utc()
        venta.anulada_por = anulada_por
        venta.motivo_anulacion = motivo

        db.commit()
        db.refresh(venta)

        return {
            "venta": venta,
            "stock_devuelto": stock_total,
            "saldo_cc_ajustado": saldo_cc_ajustado,
        }
    except Exception:
        db.rollback()
        raise
