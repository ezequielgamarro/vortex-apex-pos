"""Router de autenticación y gestión de perfiles.

Autenticación 100% local:
- POST /auth/login: emite el JWT local tras validar credenciales.
- Verificación de token/selección de usuario delegada a `app.dependencies`.

Usuarios persistidos en SQLite (tabla `usuarios`).
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.security import OAuth2PasswordRequestForm
from pydantic import BaseModel, Field, validator
from sqlalchemy.orm import Session

from app.database import get_db
from app.dependencies import (
    crear_token_acceso,
    get_current_user,
    requiere_rol,
    es_superadmin,
    UsuarioActual,
)
from app.services import usuarios_service
from app.services.login_guard import login_guard

router = APIRouter(prefix="/auth", tags=["Autenticación"])

class TokenRespuesta(BaseModel):
    """Estructura de respuesta del login."""

    access_token: str
    token_type: str = "bearer"


class AdminCrearUsuario(BaseModel):
    """Payload para crear un usuario desde la gestión del admin (con rol)."""

    nombre: str = Field(..., min_length=1, max_length=255)
    email: str
    password: str = Field(...)
    rol: str = Field("cajero", description="'admin' | 'cajero'")
    # Rubro del negocio. SOLO lo respeta el backend cuando quien crea el usuario
    # es el SuperAdministrador (ver `crear_usuario_admin`). Para un admin
    # estándar el valor se IGNORA y se hereda el rubro del comercio (el del
    # SuperAdmin). Por eso aquí basta con un valor por defecto seguro.
    rubro: str = Field("general", max_length=40)

    # Mini-validador local (repetido por claridad; no hereda de RegisterRequest).
    _normalizar_email = validator("email", allow_reuse=True)(
        lambda v: v.strip().lower()
    )


# No hay registro público: los usuarios los crea un administrador
# (`POST /auth/usuarios`) y el primero se da de alta con el asistente de primer
# arranque (`app/routers/setup.py`), que exige un código firmado por el proveedor.


@router.post("/login", response_model=TokenRespuesta, summary="Iniciar sesión")
def login(
    form_data: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
):
    """Autentica un usuario local y devuelve un token JWT.

    El body esperado es `application/x-www-form-urlencoded` con los campos
    `username` y `password` (formato OAuth2 estándar).
    """
    clave = login_guard.clave(form_data.username)
    espera = login_guard.segundos_bloqueado(clave)
    if espera:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=(
                "Demasiados intentos fallidos. "
                f"Probá de nuevo en {(espera + 59) // 60} minuto(s)."
            ),
            headers={"Retry-After": str(espera)},
        )

    usuario = usuarios_service.autenticar(db, form_data.username, form_data.password)
    if usuario is None:
        login_guard.registrar_fallo(clave)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciales incorrectas",
            headers={"WWW-Authenticate": "Bearer"},
        )
    login_guard.registrar_exito(clave)
    if not usuario.activo:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Usuario desactivado",
        )

    token = crear_token_acceso(subject=usuario.id, rol=usuario.rol)
    return TokenRespuesta(access_token=token)


@router.get("/perfil", summary="Perfil del usuario actual")
def obtener_perfil(
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Devuelve la información del usuario autenticado (id, email, nombre, rol).

    Útil para que el frontend conozca el rol y adapte la interfaz.

    Incluye `es_superadmin`: bandera AUTORITATIVA calculada en el backend que
    indica si el usuario es el SuperAdministrador de la instalación. El
    frontend la usa para decidir si muestra el selector de "rubro" (solo el
    SuperAdmin puede elegirlo); así el criterio vive en un único lugar y no se
    duplica como magic string en el cliente.
    """
    # El rubro depende de la fila completa; `UsuarioActual` no lo trae, así
    # que se consulta la BD para exponerlo en el perfil de display.
    rubro = usuarios_service.obtener_rubro(db, usuario.id)
    return {
        "id": usuario.id,
        "email": usuario.email,
        "nombre": usuario.nombre,
        "rol": usuario.rol,
        "rubro": rubro,
        "es_superadmin": es_superadmin(usuario.email),
    }


@router.get("/usuarios", summary="Listar usuarios del sistema (solo admin)")
def listar_usuarios(
    db: Session = Depends(get_db),
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
):
    """Devuelve todos los usuarios registrados. Solo accesible para administradores.

    PRIVACIDAD DEL SUPERADMIN: la cuenta del SuperAdministrador
    (`admin@pos.local`) se EXCLUYE del listado cuando quien consulta es un
    administrador estándar. Solo el propio SuperAdmin ve su fila. Así el dueño
    de la instalación opera sin exponerse a los administradores del comercio.
    """
    usuarios = usuarios_service.listar_usuarios(db, usuario.email)
    return [
        {
            "id": u.id,
            "email": u.email,
            "nombre_completo": u.nombre_completo,
            "rol": u.rol,
            "rubro": u.rubro,
            "activo": u.activo,
            "creado_en": u.creado_en,
            "es_superadmin": es_superadmin(u.email),
        }
        for u in usuarios
    ]


@router.patch(
    "/usuarios/{user_id}/rol", summary="Cambiar rol de un usuario (solo admin)"
)
def cambiar_rol(
    user_id: int,
    rol: str,
    db: Session = Depends(get_db),
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
):
    """Actualiza el rol de un usuario. Solo accesible para administradores.

    `rol` debe ser 'admin' o 'cajero'.
    """
    target = usuarios_service.cambiar_rol(db, user_id, rol, usuario.id, usuario.email)
    return {
        "id": target.id,
        "email": target.email,
        "rol": target.rol,
    }


@router.post(
    "/usuarios",
    summary="Crear un usuario con rol (solo admin)",
    status_code=status.HTTP_201_CREATED,
)
def crear_usuario_admin(
    data: AdminCrearUsuario,
    db: Session = Depends(get_db),
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
):
    """Crea un nuevo usuario asignándole el rol que el admin elija.

    - email único (409 si ya existe)
    - rol válido: 'admin' o 'cajero'
    - el usuario se crea siempre activo
    """
    nuevo = usuarios_service.crear_usuario(
        db,
        nombre=data.nombre,
        email=data.email,
        password=data.password,
        rol=data.rol,
        rubro=data.rubro,
        actor_id=usuario.id,
        actor_email=usuario.email,
    )
    return {
        "id": nuevo.id,
        "email": nuevo.email,
        "nombre_completo": nuevo.nombre_completo,
        "rol": nuevo.rol,
        "rubro": nuevo.rubro,
        "activo": nuevo.activo,
        "creado_en": nuevo.creado_en,
    }


@router.patch(
    "/usuarios/{user_id}/estado",
    summary="Activar o desactivar un usuario (solo admin)",
)
def cambiar_estado_usuario(
    user_id: int,
    activo: bool,
    db: Session = Depends(get_db),
    usuario: UsuarioActual = Depends(requiere_rol("admin")),
):
    """Habilita (`activo=true`) o deshabilita (`activo=false`) un usuario.

    Regla de seguridad: un admin no puede desactivarse a sí mismo (si no,
    se quedaría fuera del sistema sin saberlo).
    """
    target = usuarios_service.cambiar_estado(
        db, user_id, activo, usuario.id, usuario.email
    )
    return {
        "id": target.id,
        "email": target.email,
        "activo": target.activo,
    }
