"""Router de EXPORTACIÓN TOTAL de datos del comercio (respaldo completo).

Objetivo de negocio:
    Permitir al ADMINISTRADOR descargar TODA la información de su negocio en
    un único libro Excel (.xlsx) con varias hojas, INCLUSO si la licencia está
    vencida. Es la garantía de "no rehén de datos": los datos del comercio son
    del comercio y debe poder recuperarlos en cualquier momento.

Diseño (por qué es seguro):
    - Es un endpoint de LECTURA (GET). El middleware de licencia
      (`app/middleware/licencia.py` -> `requiere_bloqueo`) SOLO bloquea la
      ESCRITURA (POST/PUT/PATCH/DELETE) sobre /ventas, /arqueo y /productos.
      Por lo tanto este GET queda PERMITIDO aun con la licencia vencida,
      sin necesidad de modificar el middleware.
    - La ruta NO vive bajo los prefijos bloqueados (se expone como
      `/exportar-todo`), reforzando que sea independiente del bloqueo.
    - Solo el rol 'admin' puede invocarla (`requiere_rol("admin")`): el cajero
      no exporta el respaldo completo (decisión de negocio del comercio).

Hoja por tabla (decisiones de contenido):
    - Productos : catálogo completo (activos e inactivos).
    - Ventas    : historial con artículos agregados en texto legible.
    - Caja      : arqueos (turnos) con su cuadre.
    - Clientes  : clientes con saldo + movimientos de cuenta corriente.

Librería: openpyxl (estándar de facto para .xlsx, ya usado por el proyecto en
`app/routers/productos.py`). Un único archivo binario, sin dependencias pesadas.
"""

import io

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.errors import detalle_error_interno
from app.database import get_db
from app.dependencies import UsuarioActual, requiere_rol
from app.services.errores import ErrorDeNegocio
from app.services.exportar_service import generar_respaldo_xlsx

router = APIRouter(tags=["Exportar"])


@router.get(
    "/exportar-todo",
    summary="Exportar TODOS los datos del comercio a Excel (solo admin)",
)
def exportar_todo(
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
    db: Session = Depends(get_db),
):
    """Genera un .xlsx con todas las hojas de respaldo del negocio.

    Hojas: Productos, Ventas, Caja, Clientes.
    Acceso: solo administrador. Disponible aun con licencia vencida.
    """
    try:
        buffer = io.BytesIO(generar_respaldo_xlsx(db))
        headers = {
            "Content-Disposition": "attachment; filename=respaldo_vortex_apex.xlsx",
        }
        return StreamingResponse(
            buffer,
            media_type=(
                "application/vnd.openxmlformats-officedocument."
                "spreadsheetml.sheet"
            ),
            headers=headers,
        )
    except (HTTPException, ErrorDeNegocio):
        raise
    except Exception as exc:  # pragma: no cover
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=detalle_error_interno("Error al exportar los datos", exc),
        )
