"""Punto de entrada principal de la API de Punto de Venta."""

import sys
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles

# Modelos ORM: importarlos ANTES de create_all para que las tablas de
# cada modelo queden registradas en Base.metadata.
import app.models  # noqa: F401  (efecto secundario intencional: registrar tablas)

from app.config import settings
from app.database import Base, engine
from app.dependencies import AuthError
from app.errors import detalle_error_interno
from app.services import errores
from app.routers import (
    productos,
    ventas,
    arqueo,
    reportes,
    auth,
    categorias,
    cuentas,
    configuracion,
    licencia,
    exportar,
    setup,
)


def _ruta_frontend() -> str:
    """Resuelve la carpeta de UI estática de forma robusta (dev y empaquetado).

    - Desarrollo: `frontend/` en la raíz del proyecto (junto a app/).
    - Exe PyInstaller (onefile): PyInstaller extrae `frontend` a `sys._MEIPASS`.
    - Exe PyInstaller (onedir): carpeta `frontend` junto al ejecutable.
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidate = Path(meipass) / "frontend"
        if (candidate / "index.html").exists():
            return str(candidate)
        if (Path(meipass) / "index.html").exists():
            return str(meipass)

    # Modo ejecutable empaquetado (onedir o frontend junto al .exe)
    exe_dir = Path(sys.executable).resolve().parent
    if (exe_dir / "frontend" / "index.html").exists():
        return str(exe_dir / "frontend")

    # Fallback desarrollo: raíz del proyecto = parent del paquete `app`.
    return str(Path(__file__).resolve().parent.parent / "frontend")


def _ruta_dist() -> str | None:
    """Resuelve la carpeta de distribución compilada (dist/css/app.css)."""
    frontend = Path(_ruta_frontend())
    if (frontend / "dist").exists():
        return str(frontend / "dist")
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass and (Path(meipass) / "dist").exists():
        return str(Path(meipass) / "dist")
    return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Ciclo de vida de la aplicación.

    En el arranque: crea el archivo `pos_local.db` (si no existe) y genera
    todas las tablas definidas en los modelos (arranque idempotente). Después,
    si la base está VACÍA, siembra automáticamente el usuario administrador
    por defecto (ver app.seed) para permitir el primer acceso en una PC nueva.
    """
    import logging

    from app.database import SessionLocal  # noqa: PLC0415

    logger = logging.getLogger("uvicorn.error")

    # Empaquetado no hay consola: el log va también a pos-backend.log.
    from app.registro import configurar_log_archivo  # noqa: PLC0415

    configurar_log_archivo()

    # Crea (si falta) el secreto propio de esta instalación al arrancar, no
    # recién cuando llega el primer inicio de sesión.
    from app.config import obtener_secreto  # noqa: PLC0415

    obtener_secreto()

    # Respaldo ANTES de tocar el esquema (si pasaron más de ~20 h del último).
    from app.services.backup import respaldar_si_corresponde  # noqa: PLC0415

    respaldar_si_corresponde()

    try:
        Base.metadata.create_all(bind=engine)
        logger.info("Base de datos SQLite verificada y tablas sincronizadas.")

        # Migración ligera y segura para bases pre-existentes (columnas nuevas).
        from app.migrations import run_light_migrations  # noqa: PLC0415

        _db = SessionLocal()
        try:
            run_light_migrations(_db)
        finally:
            _db.close()

        # Migraciones versionadas (Alembic): base marcada + cambios futuros.
        from app.migraciones_alembic import aplicar_migraciones  # noqa: PLC0415

        aplicar_migraciones()

        # Siembra automática del administrador en base vacía (producción).
        from app.seed import crear_admin_si_hace_falta  # noqa: PLC0415

        db = SessionLocal()
        try:
            crear_admin_si_hace_falta(db)
        finally:
            db.close()
        # Diagnóstico de archivos estáticos en el arranque
        _frontend_dir = _ruta_frontend()
        _css_file = Path(_frontend_dir) / "dist" / "css" / "app.css"
        logger.info(
            "Frontend estático configurado en: %s (app.css presente: %s)",
            _frontend_dir,
            _css_file.exists(),
        )
    except Exception:
        # No detener el arranque si la BD falla transitoriamente; el log
        # permite diagnosticar. En producción, revisar el log.
        logger.exception("Error al inicializar la base de datos.")
    yield
    engine.dispose()


_es_desarrollo = settings.ENV.strip().lower() == "development"

# Instancia de la aplicación
app = FastAPI(
    title=settings.APP_NAME,
    description="Backend para sistema de punto de venta de quiosco/drugstore.",
    version=settings.APP_VERSION,
    # La documentación interactiva describe toda la API: solo en desarrollo.
    docs_url="/docs" if _es_desarrollo else None,
    redoc_url="/redoc" if _es_desarrollo else None,
    openapi_url="/openapi.json" if _es_desarrollo else None,
    lifespan=lifespan,
)

# Configuración de CORS: solo los orígenes de la propia app (ver
# `Settings.cors_origins_list`). La sesión viaja en el header Authorization, no
# en cookies, por eso no se habilitan credenciales.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins_list,
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)


# Middleware de licencia (bloqueo por falta de pago). Se agrega DESPUÉS
# de CORS para que envuelva las respuestas (incluye las de bloqueo).
from app.middleware.licencia import LicenciaMiddleware  # noqa: E402

app.add_middleware(LicenciaMiddleware)

# Cabeceras de seguridad (CSP estricta, nosniff, anti-clickjacking). Se agrega
# AL FINAL para que sea el middleware más externo y alcance TODAS las
# respuestas, incluidas las de bloqueo por licencia (402) y los errores.
from app.middleware.seguridad import CabecerasSeguridadMiddleware  # noqa: E402

app.add_middleware(CabecerasSeguridadMiddleware)


# Manejador de errores de autenticación/autorización
@app.exception_handler(AuthError)
async def auth_error_handler(request: Request, exc: AuthError):
    return JSONResponse(
        status_code=exc.status_code,
        content={"detail": exc.detalle},
    )


# Errores de negocio de los servicios → código HTTP. Un tipo nuevo de error se
# agrega a este mapa, sin tocar los servicios ni los routers.
_STATUS_ERROR_NEGOCIO = {
    errores.DatoInvalido: 400,
    errores.SinPermiso: 403,
    errores.NoEncontrado: 404,
    errores.Conflicto: 409,
    errores.NoProcesable: 422,
}


@app.exception_handler(errores.ErrorDeNegocio)
async def error_de_negocio_handler(request: Request, exc: errores.ErrorDeNegocio):
    status_code = next(
        (s for tipo, s in _STATUS_ERROR_NEGOCIO.items() if isinstance(exc, tipo)), 400
    )
    return JSONResponse(status_code=status_code, content={"detail": exc.detalle})


# Manejador global de excepciones no controladas
@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    """Devuelve un error 500 genérico sin filtrar detalles internos."""
    return JSONResponse(
        status_code=500,
        content={"detail": detalle_error_interno("Error interno del programa", exc)},
    )


# ============================================================
# RUTAS DE SISTEMA (healthcheck) — deben registrarse ANTES de montar el
# StaticFiles en "/". Si la montura "/" (catch-all) se registrara antes,
# interceptaría TODA ruta y /health (el healthcheck del wrapper Electron)
# jamás llegaría aquí → pantalla blanca porque el backend "no responde".
# ============================================================
@app.get("/health", tags=["Health"])
def health() -> dict:
    """Healthcheck interno para Electron / orquestadores."""
    return {"status": "healthy"}


@app.get("/", tags=["Health"])
def root() -> RedirectResponse:
    """Raíz: redirige a la UI de login servida como estático."""
    return RedirectResponse(url="/login.html")


# ============================================================
# REGISTRO DE ROUTERS DE LA API
# IMPORTANTE: deben registrarse ANTES del app.mount("/", StaticFiles...)
# para que el prefijo /api (y demás rutas) se resuelvan correctamente.
# Si el mount estático se registra primero, captura TODAS las rutas
# (incluido /api/*) y solo sirve GET/HEAD → POST/otros devuelven
# "Method Not Allowed" / 404 en la API.
# ============================================================
app.include_router(productos.router, prefix=settings.API_PREFIX)
app.include_router(ventas.router, prefix=settings.API_PREFIX)
app.include_router(arqueo.router, prefix=settings.API_PREFIX)
app.include_router(reportes.router, prefix=settings.API_PREFIX)
app.include_router(auth.router, prefix=settings.API_PREFIX)
app.include_router(setup.router, prefix=settings.API_PREFIX)
app.include_router(categorias.router, prefix=settings.API_PREFIX)
app.include_router(cuentas.router, prefix=settings.API_PREFIX)
app.include_router(configuracion.router, prefix=settings.API_PREFIX)
app.include_router(licencia.router, prefix=settings.API_PREFIX)
# Exportación total de datos (respaldo). GET -> NO se bloquea por licencia,
# y NO vive bajo los prefijos bloqueados: disponible aun con licencia vencida.
app.include_router(exportar.router, prefix=settings.API_PREFIX)

# Servir la carpeta dist compilada si existe (permite resolver /dist/* directamente)
_dist_dir = _ruta_dist()
if _dist_dir:
    app.mount("/dist", StaticFiles(directory=_dist_dir), name="dist")

# Servir el frontend estático SIEMPRE EN ÚLTIMO LUGAR (catch-all)
app.mount("/", StaticFiles(directory=_ruta_frontend(), html=True), name="frontend")
