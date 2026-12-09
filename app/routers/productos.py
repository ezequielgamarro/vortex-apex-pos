"""Router de operaciones CRUD para Productos y consulta de stock bajo.

Persistencia local vía SQLAlchemy + SQLite. El `db` se inyecta con
`Depends(get_db)` y las operaciones usan los modelos ORM (`app.models.Producto`).
"""

import io
from decimal import Decimal
from typing import List
from uuid import UUID

from fastapi import (
    APIRouter,
    Depends,
    File,
    HTTPException,
    Query,
    UploadFile,
    status,
)
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.errors import detalle_error_interno
from app.database import get_db
from app.dependencies import get_current_user, requiere_rol, UsuarioActual

from app.models import Producto
from app.schemas.producto import ProductoCreate, ProductoUpdate, ProductoOut
from app.services import productos_service
from app.services.errores import ErrorDeNegocio
# Se re-exportan por compatibilidad (los tests usan rp._quitar_guarda_formula).
from app.services.productos_service import (  # noqa: F401
    _quitar_guarda_formula,
    _texto_seguro,
)

router = APIRouter(prefix="/productos", tags=["Productos"])

def _sin_costos(producto: Producto, usuario: UsuarioActual) -> ProductoOut:
    """Producto listo para devolver: un cajero no recibe costo ni margen.

    Se arma una copia del esquema de salida; el objeto ORM no se toca (mutarlo
    podría guardarse sin querer en el próximo commit de la sesión).
    """
    salida = ProductoOut.model_validate(producto)
    if usuario.rol != "admin":
        salida = salida.model_copy(
            update={"costo": None, "porcentaje_ganancia": None}
        )
    return salida


# Límites de la importación desde Excel (evita agotar la memoria con un archivo
# gigante o comprimido a propósito).
_MAX_IMPORT_BYTES = 10 * 1024 * 1024
_MAX_IMPORT_FILAS = 20000


@router.get("", response_model=List[ProductoOut], summary="Listar productos")
def listar_productos(
    categoria: str | None = None,
    activo: bool | None = None,
    estado_stock: str | None = None,  # 'bajo' | 'agotado' | 'disponible'
    orden: str = "nombre",  # 'nombre' | 'precio' | 'stock' | 'categoria'
    dir_: str = Query("asc", alias="dir"),  # asc | desc (URI: ?dir=asc)
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Devuelve el catálogo de productos con filtros + orden (toolbar inventario).

    Filtros opcionales:
      - categoria   : coincidencia exacta con la categoría textual del producto.
      - activo      : true/false → sólo activos/inactivos.
      - estado_stock: 'bajo' (stock <= mínimo), 'agotado' (stock == 0),
                      'disponible' (resto, sin bajo ni agotado).
    Orden (whitelist para impedir SQLi):
      - orden: nombre | precio | stock | categoria
      - dir : asc | desc
    """
    try:
        productos = productos_service.listar_productos(
            db, categoria, activo, estado_stock, orden, dir_
        )
        return [_sin_costos(p, usuario) for p in productos]
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al listar productos", exc),
        )


@router.get(
    "/bajo-stock",
    response_model=List[ProductoOut],
    summary="Consultar alerta de bajo stock",
)
def productos_bajo_stock(
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Devuelve los productos cuyo stock actual es menor o igual al stock mínimo."""
    try:
        productos = productos_service.productos_bajo_stock(db)
        return [_sin_costos(p, usuario) for p in productos]
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al consultar bajo stock", exc),
        )


@router.get(
    "/codigo/{codigo_barras}",
    response_model=ProductoOut,
    summary="Buscar producto por código de barras",
)
def buscar_por_codigo(
    codigo_barras: str,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Busca un producto activo por su código de barras/SKU.

    Especialmente útil en el punto de venta con lector de código de barras.
    """
    try:
        producto = productos_service.buscar_por_codigo(db, codigo_barras)
        return _sin_costos(producto, usuario)
    except ErrorDeNegocio:
        raise
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al buscar por código de barras", exc),
        )


@router.patch(
    "/{producto_id}/stock",
    response_model=ProductoOut,
    summary="Reponer / ajustar stock",
)
def ajustar_stock(
    producto_id: UUID,
    cantidad: Decimal = Query(..., ge=-999_999_999, le=999_999_999),
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
    db: Session = Depends(get_db),
):
    """Ajusta el stock de un producto (reposición de inventario).

    Envía `cantidad`, que puede ser positiva (reponer) o negativa (baja/ajuste).
    Para productos por peso admite fracciones (Decimal); el stock nunca puede
    quedar negativo.
    """
    try:
        return productos_service.ajustar_stock(db, producto_id, cantidad)
    except ErrorDeNegocio:
        raise
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al ajustar stock", exc),
        )


# ========================= EXPORTAR / IMPORTAR XLSX =========================
@router.get(
    "/exportar",
    summary="Exportar el catálogo de productos a Excel (.xlsx)",
)
def exportar_productos(
    # Solo admin: la planilla incluye costo y margen de cada producto.
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
    db: Session = Depends(get_db),
):
    """Genera y descarga un .xlsx con TODO el catálogo (activos e inactivos).

    Pensado para respaldo, edición masiva y carga entre instalaciones. El
    archivo resultante es re-importable tal cual (columnas idénticas).
    """
    try:
        buffer = io.BytesIO(productos_service.exportar_catalogo_xlsx(db))
        headers = {
            "Content-Disposition": "attachment; filename=inventario.xlsx",
        }
        return StreamingResponse(
            buffer,
            media_type=(
                "application/vnd.openxmlformats-officedocument." "spreadsheetml.sheet"
            ),
            headers=headers,
        )
    except ErrorDeNegocio:
        raise
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al exportar productos", exc),
        )


@router.post(
    "/importar",
    summary="Importar/actualizar productos desde Excel (.xlsx) (solo admin)",
)
async def importar_productos(
    archivo: UploadFile = File(..., description="Archivo .xlsx de inventario"),
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
    db: Session = Depends(get_db),
):
    """Carga masiva de catálogo desde .xlsx (upsert por código de barras).

    Estrategia (FIRME pero NUNCA destructiva):
      - Si la fila trae `codigo_barras` y YA existe un producto con ese código,
        se ACTUALIZA (upsert) — clave natural del comercio.
      - Si no existe (o no trae código), se CREA un producto nuevo.
      - El import es TOLERANTE: las filas con error se reportan y se omiten;
        las válidas se aplican. NO revierte todo por una fila mala.
      - Se aplica todo en una transacción por lote (commit al final).
      (La lógica de upsert vive en `productos_service.importar_filas`.)

    Devuelve un resumen: creados, actualizados, omitidos y detalle de errores.
    """
    nombre_archivo = (archivo.filename or "").lower()
    if not nombre_archivo.endswith((".xlsx", ".xlsm")):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Formato no soportado. Subí un archivo .xlsx de Excel.",
        )

    try:
        from openpyxl import load_workbook

        # Se lee 1 byte de más para detectar el exceso sin cargar todo el archivo.
        contenido = await archivo.read(_MAX_IMPORT_BYTES + 1)
        if len(contenido) > _MAX_IMPORT_BYTES:
            raise HTTPException(
                status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                detail=f"El archivo supera el máximo de {_MAX_IMPORT_BYTES // (1024 * 1024)} MB.",
            )
        try:
            wb = load_workbook(io.BytesIO(contenido), data_only=True, read_only=True)
            ws = wb.active
        except Exception:  # zip roto, xml inválido, otro formato renombrado...
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="No se pudo leer el archivo. Abrilo en Excel, guardalo como .xlsx y probá de nuevo.",
            )

        filas = []
        for fila_xl in ws.iter_rows(values_only=True):
            filas.append(fila_xl)
            if len(filas) > _MAX_IMPORT_FILAS + 1:
                raise HTTPException(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    detail=f"El archivo tiene más de {_MAX_IMPORT_FILAS} filas.",
                )
        if not filas:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="El archivo está vacío.",
            )

        return productos_service.importar_filas(db, filas)
    except ErrorDeNegocio:
        raise
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al importar productos", exc),
        )


@router.get("/{producto_id}", response_model=ProductoOut, summary="Obtener un producto")
def obtener_producto(
    producto_id: UUID,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Devuelve el detalle de un producto específico por su ID."""
    try:
        producto = productos_service.obtener_producto(db, producto_id)
        return _sin_costos(producto, usuario)
    except ErrorDeNegocio:
        raise
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al obtener el producto", exc),
        )


@router.post(
    "",
    response_model=ProductoOut,
    status_code=status.HTTP_201_CREATED,
    summary="Crear un producto",
)
def crear_producto(
    producto: ProductoCreate,
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
    db: Session = Depends(get_db),
):
    """Registra un nuevo producto en el catálogo."""
    try:
        return productos_service.crear_producto(db, producto.model_dump())
    except ErrorDeNegocio:
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al crear el producto", exc),
        )


@router.patch(
    "/{producto_id}", response_model=ProductoOut, summary="Editar un producto"
)
def editar_producto(
    producto_id: UUID,
    producto: ProductoUpdate,
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
    db: Session = Depends(get_db),
):
    """Actualiza uno o más campos de un producto existente."""
    try:
        return productos_service.editar_producto(
            db, producto_id, producto.model_dump(exclude_unset=True)
        )
    except ErrorDeNegocio:
        raise
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al editar el producto", exc),
        )


@router.delete(
    "/{producto_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Eliminar un producto",
)
def eliminar_producto(
    producto_id: UUID,
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
    db: Session = Depends(get_db),
):
    """Elimina un producto del catálogo de forma definitiva."""
    try:
        productos_service.eliminar_producto(db, producto_id)
        return None
    except ErrorDeNegocio:
        raise
    except HTTPException:
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al eliminar el producto", exc),
        )
