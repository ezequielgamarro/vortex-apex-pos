"""venta_items.subtotal: importe exacto cobrado por el ítem.

En una venta por importe de un producto por peso ("$10 de queso") el precio
unitario guardado es importe / cantidad redondeada, y `cantidad × precio`
reconstruía $9,999 en vez de $10. El subtotal se guarda tal como se cobró.
Las filas anteriores quedan en NULL y se recalculan con la fórmula vieja.

Idempotente: en una base nueva `create_all` ya crea la columna antes de que
corra Alembic.

Revision ID: 0003
Revises: 0002
"""

import sqlalchemy as sa
from alembic import op

revision = "0003"
down_revision = "0002"
branch_labels = None
depends_on = None


def _tiene_columna() -> bool:
    columnas = sa.inspect(op.get_bind()).get_columns("venta_items")
    return any(c["name"] == "subtotal" for c in columnas)


def upgrade() -> None:
    if not _tiene_columna():
        with op.batch_alter_table("venta_items") as tabla:
            tabla.add_column(sa.Column("subtotal", sa.Numeric(12, 2), nullable=True))


def downgrade() -> None:
    if _tiene_columna():
        with op.batch_alter_table("venta_items") as tabla:
            tabla.drop_column("subtotal")
