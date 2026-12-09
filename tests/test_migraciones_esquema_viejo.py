"""Una base con el esquema más viejo queda igual al modelo actual al arrancar.

Parte de las tablas con las columnas de la primera versión (BASE_ORIGINAL,
congelada: no se toca), corre lo mismo que el arranque (`run_light_migrations`
y Alembic hasta head) sobre una base temporal propia y exige que cada tabla
tenga todas las columnas del modelo.

Si agregás una columna al modelo y este test falla, falta su migración: una
revisión nueva en app/migraciones/versions/ (no se agrega a BASE_ORIGINAL).
Así se evita otro hueco como el de la 1.4.0, que no lo vio ningún test.
"""

import os
import tempfile

os.environ.setdefault("USER_DATA_DIR", tempfile.mkdtemp(prefix="pos_test_"))

from alembic import command  # noqa: E402
from sqlalchemy import MetaData, Table, create_engine, inspect  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402

import app.models  # noqa: E402,F401  (registra las tablas)
from app.database import Base  # noqa: E402
from app.migraciones_alembic import REVISION_BASE, _config  # noqa: E402
from app.migrations import run_light_migrations  # noqa: E402

BASE_ORIGINAL = {
    "arqueo": ("id", "fecha_apertura", "fecha_cierre", "monto_inicial", "monto_esperado",
               "monto_real", "diferencia", "estado", "observaciones_apertura",
               "observaciones_cierre", "creado_en"),
    "arqueo_movimientos": ("id", "arqueo_id", "tipo", "monto", "concepto", "metodo_pago", "fecha"),
    "categorias": ("id", "nombre", "creado_en"),
    "clientes": ("id", "nombre", "saldo_deuda", "creado_en"),
    "configuracion_negocio": ("id", "nombre", "creado_en", "actualizado_en"),
    "licencia": ("id", "cliente_id", "fecha_vencimiento", "dias_gracia", "ultimo_ping",
                 "estado", "actualizado_en"),
    "movimientos_cuenta": ("id", "cliente_id", "fecha", "tipo", "monto", "venta_id", "concepto"),
    "productos": ("id", "nombre", "descripcion", "codigo_barras", "precio", "stock",
                  "stock_minimo", "categoria", "tipo_unidad", "activo", "creado_en",
                  "actualizado_en"),
    "usuarios": ("id", "email", "nombre_completo", "password_hash", "rol", "activo", "creado_en"),
    "venta_items": ("id", "venta_id", "producto_id", "cantidad", "precio_unitario", "descuento"),
    "ventas": ("id", "folio", "fecha", "total", "metodo_pago", "cliente", "creado_en"),
}


def _crear_base_vieja(engine) -> None:
    vieja = MetaData()
    for nombre, tabla in Base.metadata.tables.items():
        cols = [c._copy() for c in tabla.columns if c.name in BASE_ORIGINAL.get(nombre, ())]
        Table(nombre, vieja, *cols)
    vieja.create_all(engine)


def test_base_vieja_queda_con_todas_las_columnas_del_modelo(tmp_path):
    engine = create_engine(f"sqlite:///{(tmp_path / 'vieja.db').as_posix()}")
    _crear_base_vieja(engine)

    # Mismo orden que app.main: create_all (tablas nuevas), ligeras, Alembic.
    Base.metadata.create_all(engine)
    with Session(engine) as db:
        run_light_migrations(db)
    cfg = _config()
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.stamp(cfg, REVISION_BASE)
        command.upgrade(cfg, "head")

    insp = inspect(engine)
    faltan = {
        f"{nombre}.{c.name}"
        for nombre, tabla in Base.metadata.tables.items()
        for c in tabla.columns
        if c.name not in {x["name"] for x in insp.get_columns(nombre)}
    }
    engine.dispose()
    assert not faltan, f"Columnas del modelo sin migración: {sorted(faltan)}"


def test_la_base_original_no_cambio():
    """BASE_ORIGINAL es historia: solo puede achicarse si se borra una tabla."""
    for nombre, cols in BASE_ORIGINAL.items():
        assert nombre in Base.metadata.tables, nombre
        modelo = {c.name for c in Base.metadata.tables[nombre].columns}
        assert set(cols) <= modelo, (nombre, set(cols) - modelo)
