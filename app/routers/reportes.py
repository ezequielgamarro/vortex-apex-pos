"""Router de reportes agregaciones y KPIs para el dashboard.

Persistencia local vía SQLAlchemy + SQLite con `db: Session = Depends(get_db)`.
Las consultas viven en `app/services/reportes_service.py`; acá solo se validan
parámetros, se llama al servicio y se traducen los errores a HTTP.
"""

from datetime import date

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session

from app.errors import detalle_error_interno
from app.database import get_db
from app.dependencies import requiere_rol, UsuarioActual
from app.schemas.reporte import DashboardOut
from app.services import reportes_service
from app.services.errores import ErrorDeNegocio

# Todos los endpoints de este router son SOLO para administradores.
# Se aplica como dependencia a nivel de router para garantizar RBAC uniforme:
# cualquier ruta nueva hereda automáticamente la restricción (defensa en
# profundidad junto al filtrado del menú y RUTAS_SOLO_ADMIN del guard.js).
router = APIRouter(
    prefix="/reportes",
    tags=["Reportes"],
    dependencies=[Depends(requiere_rol("admin"))],
)


@router.get("/ventas", summary="Resumen de ventas por periodo")
def resumen_ventas(
    fecha_desde: date,
    fecha_hasta: date,
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
    db: Session = Depends(get_db),
):
    """Devuelve total, cantidad de ventas y desglose por método de pago del periodo."""
    try:
        return reportes_service.resumen_ventas(db, fecha_desde, fecha_hasta)
    except ErrorDeNegocio:
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al consultar resumen de ventas", exc),
        )


@router.get("/mas-vendidos", summary="Productos más vendidos del periodo")
def productos_mas_vendidos(
    fecha_desde: date,
    fecha_hasta: date,
    limite: int = 10,
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
    db: Session = Depends(get_db),
):
    """Devuelve el ranking de productos más vendidos por cantidad en el periodo.

    La agregación (SUM cantidad e importe por producto, dentro de las ventas del
    rango) se resuelve en SQL vía una subconsulta contra `venta_items`, evitando
    traer filas innecesarias a Python.
    """
    try:
        return reportes_service.productos_mas_vendidos(
            db, fecha_desde, fecha_hasta, limite
        )
    except ErrorDeNegocio:
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al consultar más vendidos", exc),
        )


@router.get(
    "/dashboard",
    response_model=DashboardOut,
    summary="Dashboard analítico (series, top productos, métodos de pago)",
)
def dashboard(
    agrupacion: str = Query(
        "dias",
        pattern="^(dias|meses)$",
        description="'dias' (últimos N días) o 'meses' (últimos N meses).",
    ),
    rango: int = Query(
        0,
        ge=0,
        le=30,
        description=(
            "Cantidad de periodos. Si es 0, se usa el default por agrupación "
            "(dias=7, meses=6)."
        ),
    ),
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
    db: Session = Depends(get_db),
):
    """Dashboard de analítica de negocio (SOLO admin).

    Devuelve, para el periodo consultado:
      a) Serie temporal de ventas (por día o por mes).
      b) Top 5 productos más vendidos por cantidad.
      c) Distribución de ingresos por método de pago.
      + KPIs legacy de inventario (compatibilidad).

    Parámetros:
      ?agrupacion=dias|meses   Ventana de agrupación.
      ?rango=N                 Cantidad de periodos (0 = default por agrupación).

    La agregación se resuelve en SQL (GROUP BY + func.sum + strftime) para no
    traer todas las ventas a Python: O(periodos) filas en lugar de O(ventas).
    """
    try:
        return reportes_service.dashboard(db, agrupacion, rango)
    except ErrorDeNegocio:
        raise
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al consultar dashboard", exc),
        )
