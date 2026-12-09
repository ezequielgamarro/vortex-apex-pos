"""Servicio de caja (arqueo): reglas de negocio y acceso a datos.

No conoce HTTP: ante una regla incumplida lanza los errores de
`app/services/errores.py` y el router (vía `app/main.py`) los traduce.

Casos de uso: abrir, registrar movimiento manual, cerrar, consultar la caja
activa, resumen (activo o por ID) e historial. `caja_abierta_de` también la
usa el servicio de ventas.
"""

from decimal import Decimal
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import Arqueo, ArqueoMovimiento, Venta, now_utc
from app.schemas.arqueo import ArqueoApertura, ArqueoCierre, IngresoEgresoCreate
from app.services.errores import Conflicto, DatoInvalido, NoEncontrado


def caja_abierta_de(db: Session, usuario_id: int | None) -> Arqueo | None:
    """Caja abierta del usuario dado, o None si no tiene.

    Cada usuario tiene su propia caja. Compatibilidad: una caja que quedó
    abierta de una versión anterior (sin dueño) la puede usar cualquiera hasta
    que se cierre, para no dejar sin caja a un turno en curso al actualizar.
    """
    caja = (
        db.query(Arqueo)
        .filter(Arqueo.estado == "abierto", Arqueo.usuario_id == usuario_id)
        .first()
    )
    if caja is None:
        caja = (
            db.query(Arqueo)
            .filter(Arqueo.estado == "abierto", Arqueo.usuario_id.is_(None))
            .first()
        )
    return caja


def obtener_caja_activa(db: Session, usuario_id: int | None) -> Arqueo:
    """Obtiene la caja abierta del usuario. Lanza Conflicto si no tiene ninguna."""
    caja = caja_abierta_de(db, usuario_id)
    if caja is None:
        raise Conflicto("No hay una caja abierta. Abre la caja primero.")
    return caja


def puede_ver(caja: Arqueo, usuario_id: int | None, es_admin: bool) -> bool:
    """El administrador ve todas las cajas; un cajero solo las suyas."""
    return es_admin or caja.usuario_id == usuario_id


def calcular_total_esperado(monto_inicial: Decimal, totales: dict) -> Decimal:
    """Efectivo que debería haber en la gaveta (nunca negativo).

    Inicial + ventas en efectivo + ingresos manuales - egresos manuales. Única
    fuente de la fórmula: la usan el cierre y los resúmenes de caja.
    """
    total = (
        monto_inicial
        + totales["ventas_efectivo"]
        + totales["ingresos_manuales"]
        - totales["egresos_manuales"]
    )
    return max(total, Decimal("0"))


def _calcular_totales(db: Session, caja: Arqueo) -> dict:
    """Calcula los totales económicos de un arqueo (turno de caja).

    Evalúa la VENTANA TEMPORAL del arqueo —no "todas las ventas del presente"—
    para ser 100% retrocompatible con la caja activa y, a la vez, correcto para
    cajas ya cerradas:

      - Límite inferior: `fecha >= fecha_apertura` (ventas posteriores a la
        apertura que pertenecen al turno).
      - Límite superior: si `caja.fecha_cierre` existe (turno cerrado), la
        consulta se acota a `fecha <= fecha_cierre`. Así un historial cerrado
        jamás absorbe ventas de turnos posteriores. Si la caja sigue abierta
        (`fecha_cierre is None`), NO se aplica límite superior — conservando el
        comportamiento original de la caja en vivo.

    Retorna el desglose: ventas en efectivo (las que "viven" en la gaveta),
    ventas por otros medios (tarjeta/transferencia/mixto), fiado a cuenta
    corriente y los movimientos manuales (ingresos/egresos) del turno.
    """
    # Filtro inicial del turno (desde su apertura) EXCLUYENDO anuladas:
    # las ventas anuladas son soft-delete y no representan dinero real.
    condiciones_ventas = [
        Venta.fecha >= caja.fecha_apertura,
        Venta.estado != "anulada",
    ]
    # Cada caja suma SOLO las ventas de su dueño. Una caja sin dueño (abierta
    # antes de esta versión) conserva el criterio anterior: todas las del turno.
    if caja.usuario_id is not None:
        condiciones_ventas.append(Venta.usuario_id == caja.usuario_id)

    # Si la caja está cerrada, acotar la ventana por el cierre: las ventas
    # registradas DESPUÉS de su fecha_cierre pertenecen a turnos siguientes.
    if caja.fecha_cierre is not None:
        condiciones_ventas.append(Venta.fecha <= caja.fecha_cierre)

    ventas = db.query(Venta).filter(*condiciones_ventas).all()

    ventas_efectivo = Decimal("0")
    ventas_tarjeta = Decimal("0")
    ventas_transferencia = Decimal("0")
    ventas_mixto = Decimal("0")
    # Fiado a cuenta corriente: importe registrado pero NO físico en gaveta.
    ventas_credito = Decimal("0")

    for v in ventas:
        monto = Decimal(v.total)
        if v.metodo_pago == "efectivo":
            ventas_efectivo += monto
        elif v.metodo_pago == "tarjeta":
            ventas_tarjeta += monto
        elif v.metodo_pago == "transferencia":
            ventas_transferencia += monto
        elif v.metodo_pago == "mixto":
            ventas_mixto += monto
        elif v.metodo_pago == "cuenta_corriente":
            ventas_credito += monto

    # "Otros medios": todo lo que NO son ventas al contado (y tampoco fiado).
    otros_medios = ventas_tarjeta + ventas_transferencia + ventas_mixto

    # Movimientos manuales del arqueo. Solo los de EFECTIVO entran o salen de
    # la gaveta: un ingreso por tarjeta o transferencia no son billetes que el
    # cajero vaya a contar al cerrar, así que no suman al total esperado.
    # (Antes se sumaban todos y la caja daba un faltante que no existía.)
    def _es_efectivo(m) -> bool:
        return (m.metodo_pago or "efectivo") == "efectivo"

    total_ingresos = sum(
        (Decimal(m.monto) for m in caja.movimientos
         if m.tipo == "ingreso" and _es_efectivo(m)),
        Decimal("0"),
    )
    total_egresos = sum(
        (Decimal(m.monto) for m in caja.movimientos
         if m.tipo == "egreso" and _es_efectivo(m)),
        Decimal("0"),
    )

    return {
        "ventas_efectivo": ventas_efectivo,
        "ventas_tarjeta": ventas_tarjeta,
        "ventas_transferencia": ventas_transferencia,
        "ventas_mixto": ventas_mixto,
        "ventas_credito": ventas_credito,
        "otros_medios": otros_medios,
        "ingresos_manuales": total_ingresos,
        "egresos_manuales": total_egresos,
    }


def abrir_caja(db: Session, usuario_id: int | None, apertura: ArqueoApertura) -> Arqueo:
    """Abre la caja del usuario con el monto inicial.

    Lanza Conflicto si ya tiene una caja abierta. La caja queda a nombre de
    quien la abre.
    """
    try:
        if caja_abierta_de(db, usuario_id) is not None:
            raise Conflicto(
                "Ya tienes una caja abierta. Ciérrala antes de abrir una nueva."
            )
        nueva = Arqueo(
            usuario_id=usuario_id,
            monto_inicial=apertura.monto_inicial,
            estado="abierto",
            observaciones_apertura=apertura.observaciones,
        )
        db.add(nueva)
        db.commit()
        db.refresh(nueva)
        return nueva
    except Exception:
        db.rollback()
        raise


def _pesos(monto: Decimal) -> str:
    """$1.234 o $1.234,50: el mismo formato que muestra la pantalla."""
    decimales = 0 if monto == monto.to_integral_value() else 2
    texto = f"{monto:,.{decimales}f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"${texto}"


def _exigir_efectivo_disponible(db: Session, caja: Arqueo, monto: Decimal) -> None:
    """Un egreso en efectivo no puede sacar más de lo que hay en la gaveta.

    Si se permitiera, el esperado se recortaría a 0 y el faltante quedaría
    oculto al cerrar.
    """
    totales = _calcular_totales(db, caja)
    disponible = (
        Decimal(caja.monto_inicial or 0)
        + totales["ventas_efectivo"]
        + totales["ingresos_manuales"]
        - totales["egresos_manuales"]
    )
    if monto > disponible:
        raise DatoInvalido(
            f"No hay suficiente efectivo en caja: hay {_pesos(disponible)} "
            f"y el egreso es de {_pesos(monto)}."
        )


def registrar_movimiento(
    db: Session, usuario_id: int | None, movimiento: IngresoEgresoCreate
) -> ArqueoMovimiento:
    """Registra un ingreso/egreso manual en la caja activa del usuario."""
    try:
        caja = obtener_caja_activa(db, usuario_id)
        if movimiento.tipo == "egreso" and (movimiento.metodo_pago or "efectivo") == "efectivo":
            _exigir_efectivo_disponible(db, caja, Decimal(movimiento.monto))
        nuevo = ArqueoMovimiento(
            arqueo_id=caja.id,
            tipo=movimiento.tipo,
            monto=movimiento.monto,
            concepto=movimiento.concepto,
            metodo_pago=movimiento.metodo_pago,
        )
        db.add(nuevo)
        db.commit()
        db.refresh(nuevo)
        return nuevo
    except Exception:
        db.rollback()
        raise


def cerrar_caja(db: Session, usuario_id: int | None, cierre: ArqueoCierre) -> dict:
    """Cierra la caja activa y calcula el total esperado.

    Fórmula del total esperado:
        monto_inicial + ventas_efectivo + ingresos_manuales - egresos_manuales

    Compara el total esperado con el `monto_final` ingresado por el usuario
    y guarda la diferencia (sobrante/socotro).

    Devuelve un dict con `caja`, `monto_inicial`, `totales`, `total_esperado`
    y `diferencia` para que el router arme la respuesta.
    """
    try:
        caja = obtener_caja_activa(db, usuario_id)

        monto_inicial = Decimal(caja.monto_inicial or 0)
        totales = _calcular_totales(db, caja)

        total_esperado = calcular_total_esperado(monto_inicial, totales)

        monto_final = cierre.monto_final
        diferencia = monto_final - total_esperado

        # Cerrar y persistir
        caja.estado = "cerrado"
        caja.fecha_cierre = now_utc()
        caja.monto_esperado = total_esperado
        caja.monto_real = monto_final
        caja.diferencia = diferencia
        caja.observaciones_cierre = cierre.observaciones
        db.commit()

        return {
            "caja": caja,
            "monto_inicial": monto_inicial,
            "totales": totales,
            "total_esperado": total_esperado,
            "diferencia": diferencia,
        }
    except Exception:
        db.rollback()
        raise


def resumen_caja_activa(db: Session, usuario_id: int | None) -> tuple[Arqueo, dict]:
    """Caja abierta del usuario y sus totales. Lanza Conflicto si no tiene."""
    caja = obtener_caja_activa(db, usuario_id)
    return caja, _calcular_totales(db, caja)


def resumen_de_arqueo(
    db: Session, arqueo_id: UUID, usuario_id: int | None, es_admin: bool
) -> tuple[Arqueo, dict]:
    """Un arqueo cualquiera (activo o histórico) y sus totales.

    Un cajero no ve cajas ajenas: se responde igual que si no existiera
    (NoEncontrado).
    """
    caja = db.query(Arqueo).filter(Arqueo.id == arqueo_id).first()
    if caja is None or not puede_ver(caja, usuario_id, es_admin):
        raise NoEncontrado("Arqueo no encontrado.")
    return caja, _calcular_totales(db, caja)


def listar_historial(
    db: Session, usuario_id: int | None, es_admin: bool, limite: int
) -> list[Arqueo]:
    """Arqueos cerrados, del más reciente al más antiguo (tope 1..200).

    El administrador ve todos; un cajero solo los suyos.
    """
    limite = max(1, min(limite, 200))
    consulta = db.query(Arqueo).filter(Arqueo.estado == "cerrado")
    if not es_admin:
        consulta = consulta.filter(Arqueo.usuario_id == usuario_id)
    return consulta.order_by(Arqueo.fecha_cierre.desc()).limit(limite).all()
