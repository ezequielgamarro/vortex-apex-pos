"""Casos de uso de Productos: catálogo, stock y exportar/importar Excel.

Sin HTTP (lo exige tests/test_reglas_arquitectura.py): los errores de negocio
se lanzan como `app.services.errores` y `app/main.py` los traduce. El router
se ocupa de UploadFile/StreamingResponse; acá se recibe y devuelve datos.
"""

import io
from datetime import datetime
from decimal import Decimal, InvalidOperation
from typing import List, Optional
from uuid import UUID

from pydantic import ValidationError
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import Producto, VentaItem, now_utc
from app.schemas.producto import ProductoCreate
from app.services.errores import Conflicto, DatoInvalido, NoEncontrado

# Un texto que empieza con estos caracteres lo interpreta Excel como fórmula.
_INICIOS_FORMULA = ("=", "+", "-", "@", "\t", "\r")

# Columnas del Excel de inventario (orden y encabezado estable, ES).
COLUMNAS_XLSX = [
    "nombre",
    "codigo_barras",
    "categoria",
    "marca",
    "talle",
    "color",
    "tipo_papel",
    "color_bn",
    "tipo_unidad",
    "precio",
    "costo",
    "porcentaje_ganancia",
    "stock",
    "stock_minimo",
    "fecha_vencimiento",
    "activo",
]


def _texto_seguro(valor):
    """Neutraliza fórmulas al exportar: antepone ' a un texto que parezca una."""
    if isinstance(valor, str) and valor.startswith(_INICIOS_FORMULA):
        return "'" + valor
    return valor


def _quitar_guarda_formula(valor):
    """Inversa de `_texto_seguro` al importar (el ' lo puso nuestra exportación)."""
    if (
        isinstance(valor, str)
        and len(valor) > 1
        and valor[0] == "'"
        and valor[1:].startswith(_INICIOS_FORMULA)
    ):
        return valor[1:]
    return valor


def _a_decimal(valor, default: str = "0") -> Decimal:
    """Convierte una celda de Excel a Decimal de forma tolerante."""
    if valor is None or valor == "":
        return Decimal(default)
    try:
        return Decimal(str(valor).replace(",", ".").strip())
    except (InvalidOperation, ValueError):
        raise ValueError(f"valor numérico inválido: {valor!r}")


def _a_fecha(valor) -> Optional[datetime]:
    """Convierte una celda a datetime (acepta date, datetime o 'YYYY-MM-DD')."""
    if valor is None or valor == "":
        return None
    if isinstance(valor, datetime):
        return valor
    try:
        return datetime.strptime(str(valor).strip()[:10], "%Y-%m-%d")
    except ValueError:
        raise ValueError(f"fecha inválida (use AAAA-MM-DD): {valor!r}")


def _obtener(db: Session, producto_id: UUID) -> Producto:
    """Producto por id o `NoEncontrado`."""
    producto = db.query(Producto).filter(Producto.id == producto_id).first()
    if producto is None:
        raise NoEncontrado("Producto no encontrado")
    return producto


def listar_productos(
    db: Session,
    categoria: str | None,
    activo: bool | None,
    estado_stock: str | None,  # 'bajo' | 'agotado' | 'disponible'
    orden: str,  # 'nombre' | 'precio' | 'stock' | 'categoria'
    direccion: str,  # asc | desc
) -> List[Producto]:
    """Catálogo con filtros y orden (toolbar de inventario).

    Orden con whitelist de columnas para impedir inyección SQL.
    """
    query = db.query(Producto)
    if categoria:
        query = query.filter(Producto.categoria == categoria)
    if activo is not None:
        query = query.filter(Producto.activo == activo)

    if estado_stock == "bajo":
        query = query.filter(Producto.stock <= Producto.stock_minimo)
    elif estado_stock == "agotado":
        query = query.filter(Producto.stock <= 0)
    elif estado_stock == "disponible":
        query = query.filter(
            ~(Producto.stock <= Producto.stock_minimo), Producto.stock > 0
        )

    col_orden = {
        "nombre": Producto.nombre,
        "precio": Producto.precio,
        "stock": Producto.stock,
        "categoria": Producto.categoria,
    }.get((orden or "nombre").lower(), Producto.nombre)

    col_orden = (
        col_orden.desc() if (direccion or "asc").lower() == "desc" else col_orden.asc()
    )
    return query.order_by(col_orden, Producto.nombre.asc()).all()


def productos_bajo_stock(db: Session) -> List[Producto]:
    """Productos activos con stock menor o igual al stock mínimo."""
    return (
        db.query(Producto)
        .filter(Producto.activo.is_(True), Producto.stock <= Producto.stock_minimo)
        .all()
    )


def buscar_por_codigo(db: Session, codigo_barras: str) -> Producto:
    """Producto activo por código de barras/SKU (lector del punto de venta)."""
    producto = (
        db.query(Producto)
        .filter(
            Producto.codigo_barras == codigo_barras,
            Producto.activo.is_(True),
        )
        .first()
    )
    if producto is None:
        raise NoEncontrado("Producto no encontrado para ese código de barras")
    return producto


def obtener_producto(db: Session, producto_id: UUID) -> Producto:
    """Detalle de un producto por id."""
    return _obtener(db, producto_id)


def ajustar_stock(db: Session, producto_id: UUID, cantidad: Decimal) -> Producto:
    """Repone (cantidad > 0) o da de baja (cantidad < 0) el stock.

    Para productos por peso admite fracciones; el stock nunca queda negativo.
    """
    try:
        producto = _obtener(db, producto_id)
        if (
            producto.tipo_unidad not in Producto.TIPOS_UNIDAD_CONTINUOS
            and cantidad != cantidad.to_integral_value()
        ):
            raise DatoInvalido(
                f"'{producto.nombre}' se cuenta por unidades: el ajuste tiene que ser un número entero."
            )
        nuevo_stock = Decimal(producto.stock) + cantidad
        if nuevo_stock < 0:
            raise DatoInvalido(
                f"No puede quedar stock negativo para '{producto.nombre}' "
                f"(stock actual: {producto.stock}, ajuste: {cantidad:+})"
            )
        producto.stock = nuevo_stock
        producto.actualizado_en = now_utc()
        db.commit()
        db.refresh(producto)
        return producto
    except Exception:
        db.rollback()
        raise


def _commit_o_codigo_repetido(db: Session, codigo: str | None) -> None:
    """Commit; si choca el UNIQUE del código de barras, Conflicto (409) claro."""
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        if "codigo_barras" in str(exc.orig):
            raise Conflicto(f"Ya existe un producto con el código de barras «{codigo}».")
        raise


def crear_producto(db: Session, datos: dict) -> Producto:
    """Registra un nuevo producto en el catálogo."""
    try:
        nuevo = Producto(**datos)
        db.add(nuevo)
        _commit_o_codigo_repetido(db, datos.get("codigo_barras"))
        db.refresh(nuevo)
        return nuevo
    except Exception:
        db.rollback()
        raise


def editar_producto(db: Session, producto_id: UUID, datos: dict) -> Producto:
    """Actualiza los campos enviados de un producto.

    `datos` trae solo lo que mandó el cliente. Un None vacía el campo si la
    columna lo admite (quitar categoría, marca, vencimiento...); en las
    obligatorias (nombre, precio, stock...) se ignora.
    """
    try:
        target = _obtener(db, producto_id)
        columnas = Producto.__table__.columns
        datos = {
            k: v
            for k, v in datos.items()
            if v is not None or (k in columnas and columnas[k].nullable)
        }
        if not datos:
            raise DatoInvalido("No se enviaron campos para actualizar")
        for campo, valor in datos.items():
            setattr(target, campo, valor)
        target.actualizado_en = now_utc()
        _commit_o_codigo_repetido(db, datos.get("codigo_barras"))
        db.refresh(target)
        return target
    except Exception:
        db.rollback()
        raise


def eliminar_producto(db: Session, producto_id: UUID) -> None:
    """Elimina un producto del catálogo de forma definitiva.

    Si ya se vendió no se puede borrar: las ventas lo referencian y perderían
    el detalle del ticket. En ese caso se pide desactivarlo (antes la base
    rechazaba el borrado y el usuario veía un error 500 genérico).
    """
    try:
        target = _obtener(db, producto_id)
        vendido = (
            db.query(VentaItem.id).filter(VentaItem.producto_id == producto_id).first()
        )
        if vendido is not None:
            raise Conflicto(
                f"'{target.nombre}' tiene ventas registradas y no se puede eliminar. "
                "Desactivalo para que no aparezca en el punto de venta."
            )
        db.delete(target)
        db.commit()
    except Exception:
        db.rollback()
        raise


def exportar_catalogo_xlsx(db: Session) -> bytes:
    """Arma el .xlsx con TODO el catálogo (activos e inactivos).

    Pensado para respaldo, edición masiva y carga entre instalaciones: el
    archivo es re-importable tal cual (columnas idénticas).
    """
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.title = "Productos"
    ws.append(COLUMNAS_XLSX)

    productos = db.query(Producto).order_by(Producto.nombre.asc()).all()
    for p in productos:
        ws.append(
            [
                _texto_seguro(p.nombre),
                _texto_seguro(p.codigo_barras or ""),
                _texto_seguro(p.categoria or ""),
                _texto_seguro(p.marca or ""),
                _texto_seguro(p.talle or ""),
                _texto_seguro(p.color or ""),
                _texto_seguro(p.tipo_papel or ""),
                _texto_seguro(p.color_bn or ""),
                p.tipo_unidad or "unidad",
                float(p.precio or 0),
                float(p.costo or 0),
                float(p.porcentaje_ganancia or 0),
                float(p.stock or 0),
                float(p.stock_minimo or 0),
                (
                    p.fecha_vencimiento.strftime("%Y-%m-%d")
                    if p.fecha_vencimiento
                    else ""
                ),
                1 if p.activo else 0,
            ]
        )

    # Anchos de columna legibles.
    for i, _ in enumerate(COLUMNAS_XLSX, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = 18

    buffer = io.BytesIO()
    wb.save(buffer)
    return buffer.getvalue()


def _mensaje_de_fila(e: Exception) -> str:
    """Error legible de una fila (los de Pydantic traen campo y motivo)."""
    if isinstance(e, ValidationError):
        return "; ".join(
            f"'{'.'.join(str(x) for x in err['loc'])}': {err['msg']}" for err in e.errors()
        )
    return str(e)


def importar_filas(db: Session, filas: list) -> dict:
    """Carga masiva de catálogo desde las filas de un Excel (upsert por código).

    `filas[0]` es el encabezado. Estrategia FIRME pero NUNCA destructiva:
      - Si la fila trae `codigo_barras` y YA existe un producto con ese código,
        se ACTUALIZA (upsert) — clave natural del comercio.
      - Si no existe (o no trae código), se CREA un producto nuevo.
      - TOLERANTE: las filas con error se reportan y se omiten; las válidas se
        aplican. NO revierte todo por una fila mala.
      - Se aplica todo en una transacción por lote (commit al final).

    Devuelve un resumen: creados, actualizados, omitidos y detalle de errores.
    """
    try:
        # Mapear encabezados -> índice de columna (case-insensitive, tolerante).
        encabezados = [
            str(c).strip().lower() if c is not None else "" for c in filas[0]
        ]
        idx = {col: i for i, col in enumerate(encabezados) if col}

        def celda(fila, col):
            i = idx.get(col)
            valor = fila[i] if (i is not None and i < len(fila)) else None
            return _quitar_guarda_formula(valor)

        creados = 0
        actualizados = 0
        omitidos = 0
        errores: list[dict] = []

        for num, fila in enumerate(filas[1:], start=2):  # fila 1 = encabezado
            if not any(c not in (None, "") for c in fila):
                continue  # fila totalmente vacía
            try:
                nombre = celda(fila, "nombre")
                # Un nombre numérico en Excel (p. ej. 1234) llega como número.
                nombre = str(nombre).strip() if nombre is not None else ""
                if not nombre:
                    raise ValueError("'nombre' es obligatorio")

                precio = _a_decimal(celda(fila, "precio"))
                if precio <= 0:
                    raise ValueError("'precio' debe ser mayor a cero")

                tipo = (str(celda(fila, "tipo_unidad") or "unidad")).strip().lower()
                if tipo not in Producto.TIPOS_UNIDAD:
                    tipo = "unidad"

                codigo = celda(fila, "codigo_barras")
                codigo = str(codigo).strip() if codigo not in (None, "") else None

                datos = {
                    "nombre": nombre,
                    "categoria": (celda(fila, "categoria") or None),
                    "marca": (celda(fila, "marca") or None),
                    "talle": (celda(fila, "talle") or None),
                    "color": (celda(fila, "color") or None),
                    "tipo_papel": (celda(fila, "tipo_papel") or None),
                    "color_bn": (celda(fila, "color_bn") or None),
                    "tipo_unidad": tipo,
                    "precio": precio,
                    "costo": _a_decimal(celda(fila, "costo")),
                    "porcentaje_ganancia": _a_decimal(
                        celda(fila, "porcentaje_ganancia")
                    ),
                    "stock": _a_decimal(celda(fila, "stock")),
                    "stock_minimo": _a_decimal(celda(fila, "stock_minimo")),
                    "fecha_vencimiento": _a_fecha(celda(fila, "fecha_vencimiento")),
                    "activo": str(celda(fila, "activo") or "1").strip()
                    not in ("0", "false", "False", "no", "NO", ""),
                }

                # Mismas reglas que el alta a mano (límites, negativos, nombre).
                validado = ProductoCreate(codigo_barras=codigo, **datos)
                codigo = validado.codigo_barras
                datos = validado.model_dump(exclude={"codigo_barras"})

                existente = (
                    db.query(Producto).filter(Producto.codigo_barras == codigo).first()
                    if codigo
                    else None
                )

                if existente is not None:
                    for k, v in datos.items():
                        setattr(existente, k, v)
                    existente.actualizado_en = now_utc()
                    actualizados += 1
                else:
                    db.add(Producto(codigo_barras=codigo, **datos))
                    creados += 1
            except (ValueError, TypeError, AttributeError) as e:
                # Dato de la fila inválido: se reporta y se sigue. Un error de
                # la base (SQLAlchemyError) NO es culpa de la fila: corta la
                # importación entera y se revierte abajo.
                omitidos += 1
                errores.append({"fila": num, "error": _mensaje_de_fila(e)})

        db.commit()
        return {
            "creados": creados,
            "actualizados": actualizados,
            "omitidos": omitidos,
            "errores": errores[:50],  # tope para no devolver respuestas gigantes
            "mensaje": (
                f"Importación finalizada: {creados} creados, "
                f"{actualizados} actualizados, {omitidos} omitidos."
            ),
        }
    except Exception:
        db.rollback()
        raise
