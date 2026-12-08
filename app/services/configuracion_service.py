"""Servicio de la configuración global del negocio (singleton, id=1)."""

from datetime import datetime, timezone

from sqlalchemy.orm import Session

from app.models import ConfiguracionNegocio


def obtener_o_crear_configuracion(db: Session) -> ConfiguracionNegocio:
    """Devuelve la fila singleton (id=1), creándola vacía si no existe.

    Garantiza idempotencia: nunca hay más de una fila de configuración.
    Si algo falla, deshace la transacción y relanza el error.
    """
    try:
        return _obtener_o_crear(db)
    except Exception:
        db.rollback()
        raise


def actualizar_nombre_negocio(db: Session, nombre: str) -> ConfiguracionNegocio:
    """Persiste el nombre del negocio y devuelve la configuración actualizada."""
    try:
        cfg = _obtener_o_crear(db)
        cfg.nombre = nombre
        cfg.actualizado_en = datetime.now(timezone.utc).replace(tzinfo=None)
        db.commit()
        db.refresh(cfg)
        return cfg
    except Exception:
        db.rollback()
        raise


def _obtener_o_crear(db: Session) -> ConfiguracionNegocio:
    """Lee la fila id=1 o la crea vacía (confirma la creación)."""
    cfg = db.get(ConfiguracionNegocio, 1)
    if cfg is None:
        cfg = ConfiguracionNegocio(id=1, nombre="")
        db.add(cfg)
        db.commit()
        db.refresh(cfg)
    return cfg
