"""Asistente de primer arranque: alta del primer administrador de un comercio.

PROBLEMA QUE RESUELVE
  El programa es 100 % local y el proveedor necesita poder dar de alta a cada
  cliente sin dejar una cuenta con contraseña conocida en todas las
  instalaciones. La autoridad del proveedor es su llave privada Ed25519 (la misma
  de las licencias), no una cuenta dentro de la base.

FLUJO
  1. La instalación nueva arranca SIN usuarios.
  2. La pantalla `setup.html` muestra la huella de la PC.
  3. El proveedor (presencial o por WhatsApp) firma un CÓDIGO DE ALTA para esa
     huella (`tools_licencia/generar_alta.py`).
  4. El cliente pega el código y elige el nombre, el correo y la contraseña de su
     administrador. Desde ahí el administrador crea cajeros u otros
     administradores con `POST /auth/usuarios`.

SEGURIDAD
  - Solo funciona mientras no exista NINGÚN usuario; después responde 409.
  - Sin código válido (firma Ed25519 + huella de esta PC) no se crea nada.
  - Si falta la llave pública, falla cerrado (503).
"""

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import crear_token_acceso
from app.routers.auth import TokenRespuesta
from app.services import setup_service
from app.services.errores import Conflicto
from app.services.licencia_firma import LlavePublicaNoDisponible, calcular_huella
from app.services.licencia_service import cliente_id_actual
from app.services.login_guard import LoginGuard, login_guard

router = APIRouter(prefix="/setup", tags=["Primer arranque"])

_PASSWORD_MIN = 8
# Límite de intentos de recuperación (una sola clave global: no hay usuario aún).
_guardia_recuperacion = LoginGuard()
_CLAVE_RECUPERACION = "recuperacion"


class SetupEstadoOut(BaseModel):
    """Estado del primer arranque (público: no contiene datos sensibles)."""

    necesita_setup: bool
    # La huella no es secreta: sin la firma del proveedor no activa nada.
    huella: str | None = None


class SetupIn(BaseModel):
    codigo_alta: str = Field(..., min_length=10, max_length=1000)
    nombre: str = Field(..., min_length=1, max_length=255)
    email: str = Field(..., max_length=255)
    password: str = Field(..., min_length=_PASSWORD_MIN, max_length=128)


def _sin_usuarios(db: Session) -> bool:
    # Se conserva en el router: las pruebas lo reemplazan para simular una
    # instalación vacía.
    return setup_service.sin_usuarios(db)


@router.get("/estado", response_model=SetupEstadoOut, summary="¿Falta el alta inicial?")
def estado_setup(db: Session = Depends(get_db)):
    """Indica si la instalación está vacía y devuelve la huella para el alta."""
    if not _sin_usuarios(db):
        return SetupEstadoOut(necesita_setup=False)
    return SetupEstadoOut(
        necesita_setup=True, huella=calcular_huella(cliente_id_actual(db))
    )


@router.post(
    "/inicializar",
    response_model=TokenRespuesta,
    summary="Crear el primer administrador con un código de alta firmado",
)
def inicializar(data: SetupIn, db: Session = Depends(get_db)):
    if not _sin_usuarios(db):
        raise Conflicto(setup_service.MSJ_YA_CONFIGURADA)

    try:
        usuario = setup_service.crear_primer_admin(
            db, data.codigo_alta, data.nombre, data.email, data.password
        )
    except LlavePublicaNoDisponible:
        # Fail-secure: sin llave pública no se puede verificar nada.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Esta instalación no tiene la llave de verificación del "
                "proveedor. Contactá al soporte para completar la instalación."
            ),
        )

    return TokenRespuesta(
        access_token=crear_token_acceso(subject=usuario.id, rol=usuario.rol)
    )


# ---------------------------------------------------------------------------
# Recuperación de contraseña del administrador (código firmado por el proveedor)
# ---------------------------------------------------------------------------
class HuellaOut(BaseModel):
    huella: str


class RecuperarIn(BaseModel):
    codigo: str = Field(..., min_length=10, max_length=1000)
    email: str = Field(..., max_length=255)
    password: str = Field(..., min_length=_PASSWORD_MIN, max_length=128)


@router.get(
    "/huella",
    response_model=HuellaOut,
    summary="Huella de esta PC (para pedir un código de recuperación)",
)
def huella_publica(db: Session = Depends(get_db)):
    """Huella no secreta: sin la firma del proveedor no sirve para nada."""
    return HuellaOut(huella=calcular_huella(cliente_id_actual(db)))


@router.post(
    "/recuperar",
    summary="Poner una contraseña nueva a un administrador con un código firmado",
)
def recuperar_contrasena(data: RecuperarIn, db: Session = Depends(get_db)):
    """Flujo para un administrador que olvidó su contraseña (cliente remoto).

    El cliente le manda su huella al proveedor; este devuelve un código `VXR`
    firmado, atado a esa PC, con vencimiento y de un solo uso. Sin el código no
    se cambia nada.
    """
    espera = _guardia_recuperacion.segundos_bloqueado(_CLAVE_RECUPERACION)
    if espera:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Demasiados intentos. Probá de nuevo en {(espera + 59) // 60} minuto(s).",
            headers={"Retry-After": str(espera)},
        )

    try:
        setup_service.recuperar_contrasena(db, data.codigo, data.email, data.password)
    except setup_service.RecuperacionRechazada:
        _guardia_recuperacion.registrar_fallo(_CLAVE_RECUPERACION)
        raise
    except LlavePublicaNoDisponible:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Esta instalación no tiene la llave de verificación del "
                "proveedor. Contactá al soporte."
            ),
        )

    email = data.email.strip().lower()
    # Si estaba bloqueado por intentos fallidos, queda libre.
    _guardia_recuperacion.registrar_exito(_CLAVE_RECUPERACION)
    login_guard.registrar_exito(login_guard.clave(email))
    return {"ok": True}
