"""Manejo de errores internos: el detalle técnico va al log, no al cliente."""

import logging
import secrets

from app.registro import ruta_log

logger = logging.getLogger("uvicorn.error")


def detalle_error_interno(mensaje: str, exc: BaseException) -> str:
    """Registra el error completo en el log y devuelve un mensaje para soporte.

    Se usa como `detail=` de un HTTPException 500. El cliente no ve mensajes
    de SQLAlchemy ni datos internos: ve un código corto y dónde está el
    registro, y con ese código quien da soporte encuentra el error en el log.
    """
    codigo = secrets.token_hex(3).upper()
    logger.error("[%s] %s", codigo, mensaje, exc_info=exc)
    return (
        f"{mensaje} (código {codigo}). Si se repite, pasale este código a soporte; "
        f"el detalle quedó en {ruta_log()}"
    )
