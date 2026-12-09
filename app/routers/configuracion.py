"""Router de la configuración global del negocio.

Expone el *singleton* de configuración del comercio (ver
`models.ConfiguracionNegocio`). El nombre configurado aquí se imprime como
encabezado en los tickets de venta y de cierre de caja.

Reglas de negocio:
- Lectura (`GET`): cualquier usuario autenticado (cajero o admin), porque el
  POS lo necesita para imprimir tickets.
- Escritura (`PUT`): SOLO rol admin — es una decisión de configuración que
  afecta a toda la instalación del comercio.
"""

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.orm import Session

from app.errors import detalle_error_interno
from app.database import get_db
from app.dependencies import get_current_user, requiere_rol, UsuarioActual
from app.schemas.configuracion import ConfiguracionOut, ConfiguracionUpdate
from app.services.configuracion_service import (
    actualizar_nombre_negocio,
    obtener_o_crear_configuracion,
)

router = APIRouter(prefix="/configuracion", tags=["Configuración"])


@router.get(
    "",
    response_model=ConfiguracionOut,
    summary="Obtener la configuración del negocio",
)
def obtener_configuracion(
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Devuelve la configuración actual (nombre del negocio)."""
    try:
        return obtener_o_crear_configuracion(db)
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al leer la configuración", exc),
        )


@router.put(
    "",
    response_model=ConfiguracionOut,
    summary="Actualizar la configuración del negocio (solo admin)",
)
def actualizar_configuracion(
    datos: ConfiguracionUpdate,
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
    db: Session = Depends(get_db),
):
    """Persiste el nombre del negocio. Solo el administrador puede cambiarlo."""
    try:
        return actualizar_nombre_negocio(db, datos.nombre)
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al guardar la configuración", exc),
        )
