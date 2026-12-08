"""Límites de día en hora local, traducidos a UTC naive.

Las fechas se guardan en UTC sin zona (`models._ahora_utc`), pero el usuario
filtra por días de su calendario. Si el límite del día se arma directo en UTC,
en Argentina (UTC-3) una venta de las 22:00 cae en el día siguiente.

El POS corre en la misma PC que el usuario, así que "hora local" es la zona del
sistema operativo, la misma que usa SQLite con el modificador 'localtime'.
"""

from datetime import date, datetime, time, timezone, tzinfo
from typing import Optional


def _a_utc_naive(local: datetime, tz: Optional[tzinfo]) -> datetime:
    """Interpreta `local` en la zona `tz` (o la del sistema) y lo pasa a UTC naive."""
    con_zona = local.replace(tzinfo=tz) if tz else local.astimezone()
    return con_zona.astimezone(timezone.utc).replace(tzinfo=None)


def inicio_dia_utc(dia: date, tz: Optional[tzinfo] = None) -> datetime:
    """Primer instante del día local `dia`, en UTC naive."""
    return _a_utc_naive(datetime.combine(dia, time.min), tz)


def fin_dia_utc(dia: date, tz: Optional[tzinfo] = None) -> datetime:
    """Último instante del día local `dia`, en UTC naive."""
    return _a_utc_naive(datetime.combine(dia, time.max), tz)


def inicio_mes_utc(anio: int, mes: int, tz: Optional[tzinfo] = None) -> datetime:
    """Primer instante del mes local, en UTC naive."""
    return inicio_dia_utc(date(anio, mes, 1), tz)
