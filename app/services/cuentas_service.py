"""Servicio de Cuentas Corrientes (fiado a clientes).

Casos de uso: listar/consultar/crear clientes, registrar abonos (el efectivo
ingresa a la caja abierta) y consultar el historial de movimientos.
No conoce HTTP: los errores de negocio salen como `ErrorDeNegocio`.
"""

from decimal import Decimal
from typing import List, Optional

from sqlalchemy.orm import Session

from app.models import Arqueo, ArqueoMovimiento, Cliente, MovimientoCuenta, now_utc
from app.services.caja_service import caja_abierta_de
from app.services.errores import DatoInvalido, NoEncontrado


def listar_clientes(db: Session, solo_deudores: bool = False) -> List[Cliente]:
    """Lista los clientes activos por nombre; opcionalmente solo con deuda > 0."""
    query = db.query(Cliente).filter(Cliente.activo.is_(True))
    if solo_deudores:
        query = query.filter(Cliente.saldo_deuda > 0)
    return query.order_by(Cliente.nombre.asc()).all()


def obtener_cliente_con_movimientos(db: Session, cliente_id: int) -> Cliente:
    """Devuelve un cliente con sus movimientos cargados en la sesión.

    Lanza NoEncontrado si no existe.
    """
    cliente = db.query(Cliente).filter(Cliente.id == cliente_id).first()
    if cliente is None:
        raise NoEncontrado("Cliente no encontrado")
    # Materializar movimientos en la sesión.
    _ = list(cliente.movimientos)  # noqa: F841
    return cliente


def crear_cliente(db: Session, nombre: str, telefono: Optional[str]) -> Cliente:
    """Registra un cliente nuevo (saldo deuda inicial siempre 0).

    Lanza DatoInvalido si el nombre queda vacío tras limpiar espacios.
    """
    nombre = nombre.strip()
    if not nombre:
        raise DatoInvalido("El nombre del cliente es obligatorio.")
    try:
        nuevo = Cliente(
            nombre=nombre,
            telefono=(telefono or "").strip() or None,
        )
        db.add(nuevo)
        db.commit()
        db.refresh(nuevo)
        return nuevo
    except Exception:
        db.rollback()
        raise


def registrar_abono(
    db: Session, cliente_id: int, monto, concepto: Optional[str], usuario_id: int
) -> Cliente:
    """Registra un abono sobre la cuenta corriente de un cliente (atómico).

    1. Exige una caja abierta (el efectivo entra físicamente al turno).
    2. Reduce `saldo_deuda` del cliente. Si paga de más, el saldo queda
       negativo: es saldo a favor y se descuenta de la próxima venta fiada.
    3. Registra un MovimientoCuenta tipo 'abono'.
    4. Registra un ArqueoMovimiento 'ingreso' en la caja activa.
    """
    try:
        caja = _obtener_caja_activa_o_400(db, usuario_id)
        cliente = db.query(Cliente).filter(Cliente.id == cliente_id).first()
        if cliente is None:
            raise NoEncontrado("Cliente no encontrado")

        monto = Decimal(monto)
        if monto <= 0:
            raise DatoInvalido("El monto del abono debe ser mayor a cero.")

        deuda_actual = Decimal(cliente.saldo_deuda or 0)
        # El sobrante no se pierde: queda como saldo a favor (negativo).
        cliente.saldo_deuda = deuda_actual - monto

        concepto = (concepto or "").strip() or "Abono a cuenta corriente"
        db.add(
            MovimientoCuenta(
                cliente_id=cliente.id,
                fecha=now_utc(),
                tipo="abono",
                monto=monto,
                concepto=concepto,
            )
        )
        db.add(
            ArqueoMovimiento(
                arqueo_id=caja.id,
                tipo="ingreso",
                monto=monto,
                concepto=f"Abono {cliente.nombre} ({concepto})",
                metodo_pago="efectivo",
            )
        )

        db.commit()
        db.refresh(cliente)
        return cliente
    except Exception:
        db.rollback()
        raise


def listar_movimientos(
    db: Session, cliente_id: Optional[int] = None, limite: int = 100
) -> List[MovimientoCuenta]:
    """Historial de cargos/abonos (más recientes primero), tope 1..1000."""
    limite = max(1, min(limite, 1000))
    query = db.query(MovimientoCuenta)
    if cliente_id:
        query = query.filter(MovimientoCuenta.cliente_id == cliente_id)
    return query.order_by(MovimientoCuenta.fecha.desc()).limit(limite).all()


def _obtener_caja_activa_o_400(db: Session, usuario_id: int) -> Arqueo:
    """Caja abierta de QUIEN COBRA; si no tiene, DatoInvalido (400).

    Cada usuario tiene su caja: el abono no puede caer en el arqueo de otro
    cajero (a uno le sobraría y al otro le faltaría al cerrar).
    """
    caja = caja_abierta_de(db, usuario_id)
    if caja is None:
        raise DatoInvalido(
            "No hay una caja abierta. Es obligatorio abrir la caja para "
            "registrar el abono (el dinero ingresa al turno activo)."
        )
    return caja
