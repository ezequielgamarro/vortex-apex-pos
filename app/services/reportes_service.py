"""Servicio de reportes: agregaciones y KPIs del dashboard.

Concentra las consultas de reportes (ventas por periodo, más vendidos y
dashboard analítico) para que el router solo valide parámetros y responda.
Los límites de día usan `app.services.fechas` (día local -> UTC naive) y la
agrupación usa `strftime(..., 'localtime')`, igual que el resto del sistema.
"""

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import List

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.models import Venta, VentaItem, Producto, Arqueo
from app.schemas.reporte import (
    DashboardOut,
    DashboardKpisOut,
    UltimoArqueoOut,
    PuntoSerie,
    ProductoVendido,
    MetodoPagoDistribucion,
)
from app.services.errores import DatoInvalido
from app.services.fechas import fin_dia_utc, inicio_dia_utc, inicio_mes_utc

# Cuántos periodos devolver según la agrupación solicitada.
#   dias  -> últimos N días (7 por defecto; permite 30).
#   meses -> últimos N meses (6 por defecto; permite 12).
_RANGO_DIAS_DEFAULT = 7
_RANGO_MESES_DEFAULT = 6


# Una venta anulada no es ingreso: no suma en reportes, ranking ni panel.
# (IS NOT: una fila vieja con estado NULL cuenta como vigente.)
_NO_ANULADA = Venta.estado.is_distinct_from("anulada")
# Importe cobrado por ítem: el subtotal guardado o, en ventas anteriores a la
# migración 0003, el recalculado (ver `VentaItem.importe_cobrado`).
_IMPORTE_ITEM = func.coalesce(
    VentaItem.subtotal,
    VentaItem.cantidad * VentaItem.precio_unitario - VentaItem.descuento,
)


def _validar_rango(desde: date, hasta: date) -> None:
    if desde > hasta:
        raise DatoInvalido("La fecha «desde» es posterior a la fecha «hasta».")

def _desde_dt(desde: date) -> datetime:
    """Límite inferior (inicio del día local, en UTC naive) de un rango."""
    return inicio_dia_utc(desde)


def _hasta_dt(hasta: date) -> datetime:
    """Límite superior (fin del día local, en UTC naive) de un rango."""
    return fin_dia_utc(hasta)


def _rango_dias(n: int) -> List[str]:
    """Lista de claves 'YYYY-MM-DD' de los últimos n días (incluye hoy)."""
    hoy = date.today()
    return [
        (hoy - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(n - 1, -1, -1)
    ]


def _rango_meses(n: int) -> List[str]:
    """Lista de claves 'YYYY-MM' de los últimos n meses (incluye el actual)."""
    hoy = date.today()
    claves: List[str] = []
    y, m = hoy.year, hoy.month
    for _ in range(n):
        claves.append(f"{y:04d}-{m:02d}")
        m -= 1
        if m == 0:
            m = 12
            y -= 1
    return list(reversed(claves))


def resumen_ventas(db: Session, fecha_desde: date, fecha_hasta: date) -> dict:
    """Devuelve total, cantidad de ventas y desglose por método de pago del periodo."""
    _validar_rango(fecha_desde, fecha_hasta)
    ventas = (
        db.query(Venta)
        .filter(Venta.fecha >= _desde_dt(fecha_desde))
        .filter(_NO_ANULADA)
        .filter(Venta.fecha <= _hasta_dt(fecha_hasta))
        .all()
    )

    total = sum((Decimal(v.total) for v in ventas), Decimal("0"))
    por_metodo: dict[str, Decimal] = {}
    for v in ventas:
        por_metodo[v.metodo_pago] = por_metodo.get(
            v.metodo_pago, Decimal("0")
        ) + Decimal(v.total)

    return {
        "fecha_desde": fecha_desde,
        "fecha_hasta": fecha_hasta,
        "total_vendido": total,
        "cantidad_ventas": len(ventas),
        "por_metodo_pago": {k: v for k, v in por_metodo.items()},
    }


def productos_mas_vendidos(
    db: Session, fecha_desde: date, fecha_hasta: date, limite: int = 10
) -> list:
    """Devuelve el ranking de productos más vendidos por cantidad en el periodo.

    La agregación (SUM cantidad e importe por producto, dentro de las ventas del
    rango) se resuelve en SQL vía una subconsulta contra `venta_items`, evitando
    traer filas innecesarias a Python.
    """
    _validar_rango(fecha_desde, fecha_hasta)
    limite = max(1, min(limite, 50))

    # Subconsulta: ids de ventas dentro del periodo.
    ventas_subq = (
        db.query(Venta.id)
        .filter(Venta.fecha >= _desde_dt(fecha_desde))
        .filter(_NO_ANULADA)
        .filter(Venta.fecha <= _hasta_dt(fecha_hasta))
        .subquery()
    )

    ranking_rows = (
        db.query(
            VentaItem.producto_id,
            func.sum(VentaItem.cantidad).label("cantidad_total"),
            func.sum(_IMPORTE_ITEM).label("importe_total"),
        )
        .filter(VentaItem.venta_id.in_(db.query(ventas_subq.c.id)))
        .group_by(VentaItem.producto_id)
        .order_by(func.sum(VentaItem.cantidad).desc())
        .limit(limite)
        .all()
    )

    resultado = []
    for pid, cantidad_total, importe_total in ranking_rows:
        nombre = "Producto eliminado"
        prod = db.query(Producto).filter(Producto.id == pid).first()
        if prod is not None:
            nombre = prod.nombre
        resultado.append(
            {
                "producto_id": pid,
                "nombre": nombre,
                # Decimal: la suma puede incluir fracciones (venta por peso).
                "cantidad_total": Decimal(cantidad_total),
                "importe_total": Decimal(importe_total),
            }
        )
    return resultado


def dashboard(db: Session, agrupacion: str, rango: int) -> DashboardOut:
    """Dashboard de analítica de negocio (SOLO admin).

    Devuelve, para el periodo consultado:
      a) Serie temporal de ventas (por día o por mes).
      b) Top 5 productos más vendidos por cantidad.
      c) Distribución de ingresos por método de pago.
      + KPIs legacy de inventario (compatibilidad).

    Parámetros:
      ?agrupacion=dias|meses   Ventana de agrupación.
      ?rango=N                 Cantidad de periodos (0 = default por agrupación).

    La agregación se resuelve en SQL (GROUP BY + func.sum + strftime) para no
    traer todas las ventas a Python: O(periodos) filas en lugar de O(ventas).
    """
    # 1) Normalizar el rango según la agrupación.
    es_meses = agrupacion == "meses"
    default_rango = _RANGO_MESES_DEFAULT if es_meses else _RANGO_DIAS_DEFAULT
    n = rango if rango > 0 else default_rango
    # Límite superior técnico coherente con el patrón `le=30` del Query.
    n = max(1, min(n, 30))

    # 2) Claves de periodo esperadas y cota inferior de fecha.
    if es_meses:
        claves = _rango_meses(n)
        clave_expr = func.strftime("%Y-%m", Venta.fecha, "localtime")
    else:
        claves = _rango_dias(n)
        clave_expr = func.strftime("%Y-%m-%d", Venta.fecha, "localtime")

    # Cota inferior: inicio del periodo en hora local, pasado a UTC naive
    # (las ventas se guardan en UTC naive y se agrupan en hora local).
    hoy = date.today()
    if es_meses:
        # Primer día del mes más antiguo del rango.
        y, m = hoy.year, hoy.month
        offset = n - 1
        m -= offset
        while m <= 0:
            m += 12
            y -= 1
        desde = inicio_mes_utc(y, m)
    else:
        desde = _desde_dt(hoy - timedelta(days=n - 1))

    # 3) (a) Serie temporal: agrupada en SQL por día/mes.
    filas = (
        db.query(
            clave_expr.label("periodo"),
            func.sum(Venta.total).label("total"),
            func.count(Venta.id).label("cantidad"),
        )
        .filter(Venta.fecha >= desde)
        .filter(_NO_ANULADA)
        .group_by(clave_expr)
        .all()
    )
    por_periodo = {p: (Decimal(t or 0), int(c or 0)) for (p, t, c) in filas}
    serie_ventas = [
        PuntoSerie(
            periodo=p,
            total=por_periodo.get(p, (Decimal("0"), 0))[0],
            cantidad=por_periodo.get(p, (Decimal("0"), 0))[1],
        )
        for p in claves
    ]

    # Totales globales del periodo consultado.
    ventas_totales = sum((pt.total for pt in serie_ventas), Decimal("0"))
    cantidad_ventas = sum((pt.cantidad for pt in serie_ventas), 0)

    # 4) (b) Top 5 productos por cantidad (en SQL, sin N+1 de ventas).
    ventas_subq = (
        db.query(Venta.id).filter(Venta.fecha >= desde).filter(_NO_ANULADA).subquery()
    )
    top_rows = (
        db.query(
            VentaItem.producto_id,
            func.sum(VentaItem.cantidad).label("cantidad_total"),
            func.sum(_IMPORTE_ITEM).label("importe_total"),
        )
        .filter(VentaItem.venta_id.in_(db.query(ventas_subq.c.id)))
        .group_by(VentaItem.producto_id)
        .order_by(func.sum(VentaItem.cantidad).desc())
        .limit(5)
        .all()
    )
    # Resolver nombres en UNA sola consulta (evita el N+1 del endpoint legacy).
    ids_top = [row[0] for row in top_rows]
    nombres = {}
    if ids_top:
        for pid, pnombre in (
            db.query(Producto.id, Producto.nombre)
            .filter(Producto.id.in_(ids_top))
            .all()
        ):
            nombres[pid] = pnombre
    top_productos = [
        ProductoVendido(
            producto_id=str(pid),
            nombre=nombres.get(pid, "Producto eliminado"),
            cantidad=Decimal(cantidad_total or 0),
            importe=Decimal(importe_total or 0),
        )
        for (pid, cantidad_total, importe_total) in top_rows
    ]

    # 5) (c) Distribución por método de pago (en SQL con GROUP BY).
    metodos_rows = (
        db.query(
            Venta.metodo_pago,
            func.sum(Venta.total).label("total"),
            func.count(Venta.id).label("cantidad"),
        )
        .filter(Venta.fecha >= desde)
        .filter(_NO_ANULADA)
        .group_by(Venta.metodo_pago)
        .all()
    )
    por_metodo_pago = [
        MetodoPagoDistribucion(
            metodo_pago=m,
            total=Decimal(t or 0),
            cantidad=int(c or 0),
        )
        for (m, t, c) in metodos_rows
    ]

    # 6) KPIs legacy de inventario (compatibilidad con el dashboard previo).
    productos = db.query(Producto).filter(Producto.activo.is_(True)).all()
    total_productos = len(productos)
    bajo_stock = sum(
        1 for p in productos if Decimal(p.stock) <= Decimal(p.stock_minimo)
    )
    ventas_hoy = (
        db.query(Venta)
        .filter(Venta.fecha >= _desde_dt(hoy))
        .filter(_NO_ANULADA)
        .filter(Venta.fecha <= _hasta_dt(hoy))
        .all()
    )
    total_ventas_hoy = sum((Decimal(v.total) for v in ventas_hoy), Decimal("0"))

    ultimo = (
        db.query(Arqueo)
        .filter(Arqueo.estado == "cerrado")
        .order_by(Arqueo.fecha_cierre.desc())
        .first()
    )
    ultimo_arqueo = (
        UltimoArqueoOut(
            id=str(ultimo.id),
            diferencia=(
                Decimal(ultimo.diferencia)
                if ultimo.diferencia is not None
                else None
            ),
        )
        if ultimo is not None
        else None
    )

    return DashboardOut(
        agrupacion=agrupacion,
        rango=n,
        serie_ventas=serie_ventas,
        top_productos=top_productos,
        por_metodo_pago=por_metodo_pago,
        ventas_totales=ventas_totales,
        cantidad_ventas=cantidad_ventas,
        kpis=DashboardKpisOut(
            total_productos=total_productos,
            productos_bajo_stock=bajo_stock,
            ventas_hoy=total_ventas_hoy,
            ultimo_arqueo=ultimo_arqueo,
        ),
    )
