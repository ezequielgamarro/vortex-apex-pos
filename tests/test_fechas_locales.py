"""Los filtros por día usan el calendario local, no el día UTC.

Bug encontrado el 2026-12-08: con las ventas guardadas en UTC naive, filtrar
"hoy" en Argentina (UTC-3) dejaba afuera las ventas después de las 21:00 y
las mostraba al día siguiente.
"""

import sqlite3
from datetime import date, datetime, timedelta, timezone

from app.services.fechas import fin_dia_utc, inicio_dia_utc, inicio_mes_utc

ARG = timezone(timedelta(hours=-3))


def test_inicio_del_dia_local_en_utc():
    assert inicio_dia_utc(date(2026, 12, 8), ARG) == datetime(2026, 12, 8, 3, 0)


def test_fin_del_dia_local_en_utc():
    fin = fin_dia_utc(date(2026, 12, 8), ARG)
    assert fin.date() == date(2026, 12, 9)
    assert (fin.hour, fin.minute, fin.second) == (2, 59, 59)


def test_venta_de_las_22_entra_en_su_dia():
    # 22:00 del 8/12 en Argentina = 01:00 UTC del 9/12.
    venta_utc = datetime(2026, 12, 9, 1, 0)
    dia = date(2026, 12, 8)
    assert inicio_dia_utc(dia, ARG) <= venta_utc <= fin_dia_utc(dia, ARG)
    assert not venta_utc <= fin_dia_utc(date(2026, 12, 7), ARG)


def test_inicio_de_mes_local():
    assert inicio_mes_utc(2026, 12, ARG) == datetime(2026, 12, 1, 3, 0)


def test_sqlite_localtime_coincide_con_la_zona_del_sistema():
    # La agrupación de reportes usa strftime(..., 'localtime'): tiene que dar el
    # mismo día local que Python para el mismo instante UTC.
    instante_utc = datetime(2026, 12, 9, 1, 30)
    esperado = (
        instante_utc.replace(tzinfo=timezone.utc).astimezone().strftime("%Y-%m-%d")
    )
    con = sqlite3.connect(":memory:")
    (obtenido,) = con.execute(
        "SELECT strftime('%Y-%m-%d', ?, 'localtime')",
        (instante_utc.isoformat(sep=" "),),
    ).fetchone()
    con.close()
    assert obtenido == esperado
