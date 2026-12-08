"""Router de operaciones para Ventas: creación con descuento de stock e historial.

Persistencia local vía SQLAlchemy + SQLite con `db: Session = Depends(get_db)`.

Las reglas (venta por peso/importe, descuento de stock atómico, anulación) y el
acceso a datos viven en `app/services/ventas_service.py`; este router solo
llama al servicio y arma la respuesta.
"""

from datetime import date
from decimal import Decimal
from typing import List, Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.errors import detalle_error_interno
from app.database import get_db
from app.dependencies import (
    get_current_user,
    requiere_rol,
    verificar_password,
    UsuarioActual,
)
from app.models import Venta
from app.schemas.venta import (
    VentaCreate,
    VentaOut,
    VentaDetalleOut,
    VentaItemOut,
    VentaItemHistorialOut,
    VentaHistorialOut,
    AnulacionOut,
    AnularVentaIn,
)
from app.services import ventas_service
from app.services.errores import ErrorDeNegocio

router = APIRouter(prefix="/ventas", tags=["Ventas"])


def _error_500(mensaje: str, exc: Exception) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        detail=detalle_error_interno(mensaje, exc),
    )


def _es_admin(usuario: UsuarioActual) -> bool:
    return usuario.rol == "admin"


@router.post(
    "",
    response_model=VentaOut,
    status_code=status.HTTP_201_CREATED,
    summary="Registrar una venta (descuenta stock; soporta venta por peso/importe)",
)
def registrar_venta(
    venta: VentaCreate,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Crea una venta, valida y descuenta el stock de cada producto vendido.

    - Si un ítem trae `importe`, se valida que el producto sea de tipo 'peso',
      se deriva la cantidad física y se descuenta la fracción equivalente.
    - La operación es atómica (un solo commit / rollback general).
    """
    try:
        return ventas_service.registrar_venta(db, usuario.id, venta)
    except (HTTPException, ErrorDeNegocio):
        raise
    except Exception as exc:  # pragma: no cover
        raise _error_500("Error al registrar la venta", exc)


@router.get("", response_model=List[VentaOut], summary="Consultar historial de ventas")
def historial_ventas(
    fecha_desde: Optional[date] = None,
    fecha_hasta: Optional[date] = None,
    cliente: Optional[str] = None,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Devuelve el historial de ventas, opcionalmente filtrado por fechas o cliente.

    Un cajero ve solo las ventas que cobró él; el administrador ve todas.
    """
    try:
        return ventas_service.listar_ventas(
            db, usuario.id, _es_admin(usuario), fecha_desde, fecha_hasta, cliente
        )
    except Exception as exc:  # pragma: no cover
        raise _error_500("Error al consultar historial de ventas", exc)


@router.post(
    "/{venta_id}/anular",
    response_model=AnulacionOut,
    summary="Anular una venta y revertir stock/saldo/caja (solo admin)",
)
def anular_venta(
    venta_id: UUID,
    data: AnularVentaIn,
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
    db: Session = Depends(get_db),
):
    """Anula una venta ACTIVA del turno abierto, revirtiendo todos sus efectos.

    Efectos revertidos (en una única transacción atómica):
      1. Stock: se devuelve la cantidad física exacta de cada ítem.
      2. Cuenta corriente: si fue fiado, se descuenta el cargo del saldo y se
         registra un movimiento compensatorio 'abono' (auditoría).
      3. Caja: la venta sale de los totales por filtro de estado ('anulada'),
         de modo que la gaveta esperada queda consistente sin movimientos extra.

    Reglas:
      - Solo admin (requiere_rol).
      - No se permite anular una venta ya anulada (409).
      - No se permite anular una venta de un turno CERRADO (409): descuadraría
        un arqueo conciliado. Usar ajuste manual de caja en ese caso.
    """
    try:
        venta = ventas_service.obtener_venta_anulable(db, venta_id)

        # La contraseña se verifica acá: el 401 es un código HTTP que el
        # servicio no conoce.
        password_hash = ventas_service.hash_password_de(db, usuario.id)
        if not password_hash or not verificar_password(data.password, password_hash):
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Contraseña incorrecta.",
            )

        r = ventas_service.anular_venta(
            db, venta, usuario.email or usuario.nombre, data.motivo
        )
        venta = r["venta"]
        return AnulacionOut(
            venta_id=venta.id,
            folio=venta.folio,
            estado=venta.estado,
            total_revertido=Decimal(venta.total),
            stock_devuelto=r["stock_devuelto"],
            saldo_cc_ajustado=r["saldo_cc_ajustado"],
            mensaje=(
                f"Venta {venta.folio} anulada. Stock y cuenta corriente revertidos."
            ),
        )
    except (HTTPException, ErrorDeNegocio):
        raise
    except Exception as exc:  # pragma: no cover
        raise _error_500("Error al anular la venta", exc)


def _serializar_historial(venta: Venta) -> VentaHistorialOut:
    """Envuelve una venta con sus ítems enriquecidos en formato historial."""
    items = [
        VentaItemHistorialOut(
            id=it.id,
            producto_id=it.producto_id,
            nombre_producto=it.producto.nombre,
            cantidad=Decimal(it.cantidad),
            precio_unitario=Decimal(it.precio_unitario),
            descuento=Decimal(it.descuento or 0),
            subtotal=(
                Decimal(it.cantidad) * Decimal(it.precio_unitario)
                - Decimal(it.descuento or 0)
            ),
        )
        for it in venta.items
    ]
    return VentaHistorialOut(
        id=venta.id,
        folio=venta.folio,
        fecha=venta.fecha,
        total=Decimal(venta.total),
        metodo_pago=venta.metodo_pago,
        cliente=venta.cliente,
        creado_en=venta.creado_en,
        items=items,
    )


@router.get(
    "/historial-detallado",
    response_model=List[VentaHistorialOut],
    summary="Historial de ventas con detalle de productos por ticket",
)
def historial_detallado(
    limite: int = 200,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Devuelve las ventas ordenadas de más reciente a más antigua, cada una
    con la lista de productos vendidos (nombre e importes). Útil para el módulo
    de Historial de Ventas agrupado por fecha."""
    try:
        ventas = ventas_service.listar_ventas_con_items(
            db, usuario.id, _es_admin(usuario), limite
        )
        return [_serializar_historial(v) for v in ventas]
    except Exception as exc:  # pragma: no cover
        raise _error_500("Error al consultar historial detallado", exc)


@router.get("/{venta_id}", response_model=VentaOut, summary="Obtener una venta")
def obtener_venta(
    venta_id: UUID,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Devuelve el detalle de una venta puntual por su ID."""
    try:
        return ventas_service.obtener_venta(db, venta_id, usuario.id, _es_admin(usuario))
    except (HTTPException, ErrorDeNegocio):
        raise
    except Exception as exc:  # pragma: no cover
        raise _error_500("Error al obtener la venta", exc)


@router.get(
    "/{venta_id}/detalle",
    response_model=VentaDetalleOut,
    summary="Obtener venta con sus ítems",
)
def obtener_detalle_venta(
    venta_id: UUID,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Devuelve una venta puntual con el detalle de todos sus ítems (productos)."""
    try:
        venta = ventas_service.obtener_venta(db, venta_id, usuario.id, _es_admin(usuario))
        items = [
            VentaItemOut(
                id=it.id,
                producto_id=it.producto_id,
                cantidad=Decimal(it.cantidad),
                precio_unitario=Decimal(it.precio_unitario),
                descuento=Decimal(it.descuento),
            )
            for it in venta.items
        ]
        return VentaDetalleOut(
            id=venta.id,
            folio=venta.folio,
            fecha=venta.fecha,
            total=Decimal(venta.total),
            metodo_pago=venta.metodo_pago,
            cliente=venta.cliente,
            creado_en=venta.creado_en,
            items=items,
        )
    except (HTTPException, ErrorDeNegocio):
        raise
    except Exception as exc:  # pragma: no cover
        raise _error_500("Error al obtener el detalle de la venta", exc)
