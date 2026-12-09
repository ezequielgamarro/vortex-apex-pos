"""Ayudas de texto para consultas."""

ESCAPE_LIKE = "\\"


def escapar_like(texto: str) -> str:
    """Escapa % y _ para que LIKE/ILIKE los tome como letras, no comodines.

    Usar con `.ilike(..., escape=ESCAPE_LIKE)`.
    """
    return (
        texto.replace(ESCAPE_LIKE, ESCAPE_LIKE * 2)
        .replace("%", ESCAPE_LIKE + "%")
        .replace("_", ESCAPE_LIKE + "_")
    )
