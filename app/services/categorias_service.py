"""Casos de uso de Categorías de productos (sin HTTP: lo exige la regla de capas)."""

from typing import List

from sqlalchemy.orm import Session

from app.models import Categoria
from app.services.texto import ESCAPE_LIKE, escapar_like


def listar_categorias(db: Session) -> List[Categoria]:
    """Devuelve todas las categorías maestras ordenadas por nombre."""
    return db.query(Categoria).order_by(Categoria.nombre.asc()).all()


def crear_categoria(db: Session, nombre: str) -> Categoria:
    """Registra una categoría maestra, idempotente por nombre.

    Si ya existe una con ese nombre (case-insensitive) devuelve la existente
    en lugar de duplicar.
    """
    nombre = nombre.strip()
    existente = (
        db.query(Categoria)
        .filter(Categoria.nombre.ilike(escapar_like(nombre), escape=ESCAPE_LIKE))
        .first()
    )
    if existente is not None:
        return existente
    try:
        nueva = Categoria(nombre=nombre)
        db.add(nueva)
        db.commit()
        db.refresh(nueva)
        return nueva
    except Exception:
        db.rollback()
        raise
