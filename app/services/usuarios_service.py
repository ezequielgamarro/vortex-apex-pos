"""Servicio de usuarios: login, perfil, roles y altas desde la gestión del admin.

Contiene las reglas de negocio que antes vivían en `app/routers/auth.py`. No
conoce HTTP: ante una regla violada lanza los errores de `app/services/errores.py`
y `app/main.py` los traduce a la respuesta con el código que corresponde.
Lo que depende del transporte (rate limit del login, 401 con
`WWW-Authenticate`, emisión del token) queda en el router.
"""

from __future__ import annotations

import re

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services.seguridad import (
    email_superadmin,
    es_superadmin,
    hash_password,
    verificar_password,
)
from app.models import Usuario
from app.services.errores import Conflicto, DatoInvalido, NoEncontrado, SinPermiso

# Rubros válidos del sistema (multi-rubro). Single Source of Truth para la
# validación del rubro que solo el SuperAdmin puede fijar. Cualquier valor
# fuera de esta lista se normaliza a 'general'.
RUBROS_VALIDOS = (
    "general",
    "panaderia_alimentos",
    "indumentaria",
    "ferreteria",
    "libreria",
)
RUBRO_DEFAULT = "general"
ROLES_VALIDOS = ("admin", "cajero")

_MSJ_ROL_INVALIDO = "Rol inválido. Debe ser 'admin' o 'cajero'."
_MSJ_SUPERADMIN_PROTEGIDO = "No tienes permisos para modificar al SuperAdministrador."
_MSJ_EMAIL_REPETIDO = "Ya existe un usuario con ese correo electrónico."


def normalizar_rubro(valor: str | None) -> str:
    """Devuelve un rubro válido o el por defecto si el valor es inválido/vacío."""
    limpio = (valor or "").strip().lower()
    return limpio if limpio in RUBROS_VALIDOS else RUBRO_DEFAULT


def autenticar(db: Session, username: str, password: str) -> Usuario | None:
    """Busca al usuario por correo y valida la contraseña.

    Devuelve el usuario si las credenciales son correctas (aunque esté
    desactivado: eso lo decide quien llama) o `None` si no lo son.
    """
    usuario = (
        db.query(Usuario).filter(Usuario.email == username.strip().lower()).first()
    )
    if usuario is None or not verificar_password(password, usuario.password_hash):
        return None
    return usuario


def obtener_rubro(db: Session, usuario_id: int) -> str:
    """Rubro del usuario para el perfil de display ('general' si no hay)."""
    u = db.query(Usuario).filter(Usuario.id == usuario_id).first()
    return (u.rubro if u is not None else None) or "general"


def listar_usuarios(db: Session, email_consulta: str) -> list[Usuario]:
    """Usuarios ordenados por nombre.

    PRIVACIDAD DEL SUPERADMIN: si quien consulta (`email_consulta`) no es el
    SuperAdmin, su cuenta se excluye del listado.
    """
    consulta = db.query(Usuario).order_by(Usuario.nombre_completo)
    if not es_superadmin(email_consulta):
        consulta = consulta.filter(Usuario.email != email_superadmin())
    return consulta.all()


# Forma mínima de un correo: algo@algo.dominio, sin espacios.
_EMAIL_VALIDO = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")


def cambiar_rol(db: Session, user_id: int, rol: str, actor_id: int, actor_email: str) -> Usuario:
    """Cambia el rol de un usuario ('admin' o 'cajero')."""
    if rol not in ROLES_VALIDOS:
        raise DatoInvalido(_MSJ_ROL_INVALIDO)
    target = db.query(Usuario).filter(Usuario.id == user_id).first()
    if target is None:
        raise NoEncontrado("Usuario no encontrado")
    # BLINDAJE DEL SUPERADMIN: un admin estándar no puede alterar la cuenta de
    # la autoridad de la instalación.
    if es_superadmin(target.email) and not es_superadmin(actor_email):
        raise SinPermiso(_MSJ_SUPERADMIN_PROTEGIDO)
    # El SuperAdmin no puede degradarse a sí mismo (perdería el control total).
    if target.id == actor_id and es_superadmin(actor_email) and rol != "admin":
        raise DatoInvalido("El SuperAdministrador no puede quitarse su propio rol.")
    # Nadie se quita a sí mismo el rol de admin: quien cambia roles es admin
    # activo, así que esto también evita que el sistema quede sin admin.
    if target.id == actor_id and rol != "admin":
        raise DatoInvalido(
            "No podés quitarte tu propio rol de administrador: pedíselo a otro administrador."
        )
    target.rol = rol
    db.commit()
    db.refresh(target)
    return target


def crear_usuario(
    db: Session,
    *,
    nombre: str,
    email: str,
    password: str,
    rol: str,
    rubro: str,
    actor_id: int,
    actor_email: str,
) -> Usuario:
    """Crea un usuario activo con el rol elegido por el admin.

    Solo el SuperAdmin fija el rubro; un admin estándar hereda el suyo.
    """
    rol = rol.strip().lower()
    if rol not in ROLES_VALIDOS:
        raise DatoInvalido(_MSJ_ROL_INVALIDO)
    if len(password or "") < 6 or not password.strip():
        raise DatoInvalido("La contraseña debe tener al menos 6 caracteres.")
    if not (nombre or "").strip():
        raise DatoInvalido("Ingresá el nombre del usuario.")

    email = email.strip().lower()
    if not _EMAIL_VALIDO.match(email):
        raise DatoInvalido("Ingresa un correo electrónico válido.")

    if db.query(Usuario).filter(Usuario.email == email).first() is not None:
        raise Conflicto(_MSJ_EMAIL_REPETIDO)

    # RUBRO (autorización por identidad): se verifica contra el email
    # autoritativo de quien crea, nunca contra el payload.
    if es_superadmin(actor_email):
        rubro_final = normalizar_rubro(rubro)
    else:
        creador = db.query(Usuario).filter(Usuario.id == actor_id).first()
        rubro_final = normalizar_rubro(creador.rubro if creador is not None else None)

    nuevo = Usuario(
        email=email,
        nombre_completo=nombre.strip(),
        password_hash=hash_password(password),
        rol=rol,
        rubro=rubro_final,
        activo=True,
    )
    db.add(nuevo)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise Conflicto(_MSJ_EMAIL_REPETIDO)
    db.refresh(nuevo)
    return nuevo


def cambiar_estado(
    db: Session, user_id: int, activo: bool, actor_id: int, actor_email: str
) -> Usuario:
    """Activa o desactiva un usuario (un admin no puede desactivarse a sí mismo)."""
    target = db.query(Usuario).filter(Usuario.id == user_id).first()
    if target is None:
        raise NoEncontrado("Usuario no encontrado")
    if es_superadmin(target.email) and not es_superadmin(actor_email):
        raise SinPermiso(_MSJ_SUPERADMIN_PROTEGIDO)
    if target.id == actor_id and not activo:
        raise DatoInvalido("No puedes desactivar tu propia cuenta.")
    target.activo = bool(activo)
    db.commit()
    db.refresh(target)
    return target
