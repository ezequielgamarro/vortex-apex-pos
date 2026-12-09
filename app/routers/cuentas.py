"""Router de Cuentas Corrientes (fiado a clientes).

Endpoints:
    GET  /clientes                 -> lista clientes (con saldo deuda).
    GET  /clientes/{id}            -> detalle + historial (movimientos).
    POST /clientes                 -> registrar un cliente nuevo.
    POST /clientes/{id}/abonos     -> registrar un abono (reduce deuda y el
                                       efectivo ingresa a la Caja abierta).
    GET  /movimientos              -> historial global de movimientos (opcional).

Reglas de negocio:
- Una venta a "cuenta corriente" (fiado) incrementa `saldo_deuda` del cliente
  y crea un MovimientoCuenta de tipo 'cargo'. (Ver routers/ventas.py.)
- Un abono reduce `saldo_deuda` y su importe físico ingresa a la Caja activa
  (ArqueoMovimiento de tipo 'ingreso'), sumando al efectivo real de la gaveta.
  Por eso, registrar abonos requiere que haya una caja abierta.
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.errors import detalle_error_interno
from app.database import get_db
from app.dependencies import get_current_user, UsuarioActual
from app.schemas.cuentas import (
    ClienteCreate,
    ClienteOut,
    DetalleClienteOut,
    AbonoCreate,
    MovimientoCuentaOut,
)
from app.services import cuentas_service
from app.services.errores import ErrorDeNegocio

router = APIRouter(tags=["Cuentas Corrientes"])

# ==========================================================================
# CLIENTES
# ==========================================================================


@router.get(
    "/clientes",
    response_model=List[ClienteOut],
    summary="Listar clientes con su saldo",
)
def listar_clientes(
    solo_deudores: bool = False,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Lista los clientes (activos), con su saldo de deuda actual.

    `solo_deudores=true` filtra aquellos cuya deuda es > 0 (vista de cobranza).
    """
    try:
        return cuentas_service.listar_clientes(db, solo_deudores)
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al listar clientes", exc),
        )


@router.get(
    "/clientes/{cliente_id}",
    response_model=DetalleClienteOut,
    summary="Detalle de un cliente y su historial",
)
def obtener_cliente(
    cliente_id: int,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Devuelve un cliente con todos sus movimientos de cuenta corriente."""
    try:
        return cuentas_service.obtener_cliente_con_movimientos(db, cliente_id)
    except (HTTPException, ErrorDeNegocio):
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al consultar cliente", exc),
        )


@router.post(
    "/clientes",
    response_model=ClienteOut,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar un cliente",
)
def crear_cliente(
    cliente: ClienteCreate,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Registra un cliente nuevo (saldo deuda inicial siempre 0)."""
    try:
        return cuentas_service.crear_cliente(db, cliente.nombre, cliente.telefono)
    except (HTTPException, ErrorDeNegocio):
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al crear el cliente", exc),
        )


# ==========================================================================
# ABONOS (pag o parcial/total de la deuda)
# ==========================================================================


@router.post(
    "/clientes/{cliente_id}/abonos",
    response_model=ClienteOut,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar un abono de un cliente (ingresa efectivo a la caja)",
)
def registrar_abono(
    cliente_id: int,
    abono: AbonoCreate,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Registra un pago (abono) de un cliente sobre su cuenta corriente.

    La operación es atómica:
      1. Exige una caja abierta (el efectivo entra físicamente al turno).
      2. Reduce `saldo_deuda` del cliente.
      3. Registra un MovimientoCuenta tipo 'abono'.
      4. Registra un ArqueoMovimiento 'ingreso' en la caja activa,
         de modo que el dinero forme parte del efectivo real de la gaveta.

    Nunca se permite que el abono deje la deuda en negativo.
    """
    try:
        return cuentas_service.registrar_abono(
            db, cliente_id, abono.monto, abono.concepto, usuario.id
        )
    except (HTTPException, ErrorDeNegocio):
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al registrar el abono", exc),
        )


# ==========================================================================
# MOVIMIENTOS (auxiliar)
# ==========================================================================


@router.get(
    "/movimientos",
    response_model=List[MovimientoCuentaOut],
    summary="Historial de movimientos de cuenta corriente",
)
def historial_movimientos(
    cliente_id: Optional[int] = None,
    limite: int = 100,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Historial de cargos/abonos, opcionalmente filtrado por cliente."""
    try:
        return cuentas_service.listar_movimientos(db, cliente_id, limite)
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al consultar movimientos", exc),
        )
