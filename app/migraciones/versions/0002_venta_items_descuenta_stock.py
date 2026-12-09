"""venta_items.descuenta_stock: si la venta descontó inventario del ítem.

Hace falta para anular bien los servicios ilimitados (stock 0): la venta no les
descuenta stock, así que la anulación tampoco debe devolvérselo. Las filas
anteriores quedan en NULL y la anulación las resuelve con la regla vieja.

Idempotente: en una base nueva `create_all` ya crea la columna antes de que
corra Alembic.

Revision ID: 0002
Revises: 0001
"""

import sqlalchemy as sa
from alembic import op

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def _tiene_columna() -> bool:
    columnas = sa.inspect(op.get_bind()).get_columns("venta_items")
    return any(c["name"] == "descuenta_stock" for c in columnas)


def upgrade() -> None:
    if not _tiene_columna():
        with op.batch_alter_table("venta_items") as tabla:
            tabla.add_column(sa.Column("descuenta_stock", sa.Boolean(), nullable=True))


def downgrade() -> None:
    if _tiene_columna():
        with op.batch_alter_table("venta_items") as tabla:
            tabla.drop_column("descuenta_stock")
