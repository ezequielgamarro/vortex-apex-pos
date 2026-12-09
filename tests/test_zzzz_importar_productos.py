"""Importación de catálogo: qué cuenta como error de fila y qué corta todo."""

import pytest
from sqlalchemy.exc import OperationalError

from app.services import productos_service


class _SesionQueFalla:
    """Sesión mínima: `add` simula una base caída."""

    def __init__(self):
        self.rollback_llamado = False
        self.commit_llamado = False

    def add(self, _obj):
        raise OperationalError("INSERT", {}, Exception("database is locked"))

    def commit(self):
        self.commit_llamado = True

    def rollback(self):
        self.rollback_llamado = True


class _SesionQueGuarda(_SesionQueFalla):
    def __init__(self):
        super().__init__()
        self.agregados = []

    def add(self, obj):
        self.agregados.append(obj)


ENCABEZADO = ["nombre", "precio"]


def test_error_de_base_corta_la_importacion_y_revierte():
    db = _SesionQueFalla()
    with pytest.raises(OperationalError):
        productos_service.importar_filas(db, [ENCABEZADO, ["Yerba", 1500]])
    assert db.rollback_llamado and not db.commit_llamado


def test_fila_con_datos_invalidos_se_reporta_y_sigue():
    db = _SesionQueGuarda()
    r = productos_service.importar_filas(
        db, [ENCABEZADO, ["Yerba", "caro"], ["", 10], ["Mate", 2500]]
    )
    assert r["creados"] == 1 and r["omitidos"] == 2
    assert [e["fila"] for e in r["errores"]] == [2, 3]
    assert db.commit_llamado and len(db.agregados) == 1
