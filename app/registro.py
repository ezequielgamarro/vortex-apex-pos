"""Registro del backend en un archivo, para dar soporte a distancia.

Empaquetado, el backend corre sin consola: lo que se escribía solo por
pantalla se perdía. Acá se guarda en `pos-backend.log`, dentro de la carpeta
de datos (la misma de `pos_local.db`), con rotación para no crecer sin fin.
"""

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path

from app.config import _dir_datos

NOMBRE_LOG = "pos-backend.log"
_TAMANIO_MAX = 1024 * 1024  # 1 MB por archivo
_COPIAS = 3

logger = logging.getLogger("uvicorn.error")


def ruta_log() -> Path:
    return _dir_datos() / NOMBRE_LOG


def configurar_log_archivo() -> None:
    """Agrega el archivo de log al logger del backend (una sola vez)."""
    ruta = ruta_log()
    if any(getattr(h, "_pos_backend", False) for h in logger.handlers):
        return
    try:
        ruta.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(
            ruta, maxBytes=_TAMANIO_MAX, backupCount=_COPIAS, encoding="utf-8"
        )
    except OSError:
        return  # sin disco escribible se sigue solo con la consola
    handler._pos_backend = True
    handler.setLevel(logging.INFO)
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
    logger.addHandler(handler)
    if logger.level == logging.NOTSET or logger.level > logging.INFO:
        logger.setLevel(logging.INFO)
