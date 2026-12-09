"""El total esperado de la caja solo cuenta los movimientos manuales en efectivo.

Bug encontrado el 2026-12-08: un ingreso manual por tarjeta se sumaba a lo que
tenía que haber en la gaveta y el cierre daba un faltante inexistente.

Prueba unitaria de `_calcular_totales`, con objetos de mentira: no toca la base.
"""

import os
import tempfile
from datetime import datetime
from decimal import Decimal
from types import SimpleNamespace

# Mismo aislamiento que el resto de los tests si este archivo corre solo.
os.environ.setdefault("USER_DATA_DIR", tempfile.mkdtemp(prefix="pos_test_"))

from app.services.caja_service import _calcular_totales  # noqa: E402


class _ConsultaVacia:
    """Imita `db.query(Venta).filter(...).all()` sin ventas en el turno."""

    def query(self, *_):
        return self

    def filter(self, *_):
        return self

    def all(self):
        return []


def _mov(tipo, monto, metodo):
    return SimpleNamespace(tipo=tipo, monto=Decimal(monto), metodo_pago=metodo)


def _caja(*movimientos):
    return SimpleNamespace(
        fecha_apertura=datetime(2026, 12, 8, 9, 0), fecha_cierre=None, usuario_id=None,
        movimientos=list(movimientos),
    )


def test_solo_efectivo_entra_al_esperado():
    caja = _caja(
        _mov("ingreso", "500", "efectivo"),
        _mov("ingreso", "700", "tarjeta"),
        _mov("egreso", "200", "efectivo"),
        _mov("egreso", "300", "transferencia"),
    )
    totales = _calcular_totales(_ConsultaVacia(), caja)
    assert totales["ingresos_manuales"] == Decimal("500")
    assert totales["egresos_manuales"] == Decimal("200")


def test_movimiento_viejo_sin_metodo_cuenta_como_efectivo():
    caja = _caja(_mov("ingreso", "100", None))
    totales = _calcular_totales(_ConsultaVacia(), caja)
    assert totales["ingresos_manuales"] == Decimal("100")
