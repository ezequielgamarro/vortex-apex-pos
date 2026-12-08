"""Servicio del primer arranque: alta del primer administrador y recuperación.

La autoridad es la llave privada del proveedor: aquí solo se VERIFICAN los
códigos firmados (ver `app/services/licencia_firma.py`). No conoce HTTP: lanza
los errores de `app/services/errores.py`; el router traduce el 503 de
`LlavePublicaNoDisponible` y aplica el límite de intentos de la recuperación.
"""

from __future__ import annotations

import re

from sqlalchemy import func
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.services.seguridad import hash_password
from app.models import Usuario, now_utc
from app.services.errores import Conflicto, DatoInvalido
from app.services.licencia_firma import (
    verificar_alta_para_maquina,
    verificar_recuperacion_para_maquina,
)
from app.services.licencia_service import _get_o_crear, cliente_id_actual
from app.services.usuarios_service import normalizar_rubro

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
# Mismo formato que valida configurar_cliente.py.
_CLIENTE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,118}[a-z0-9]$")

MSJ_EMAIL_INVALIDO = "Ingresa un correo electrónico válido."
MSJ_YA_CONFIGURADA = "Esta instalación ya fue configurada."


class RecuperacionRechazada(DatoInvalido):
    """El código de recuperación no se pudo aplicar (cuenta como intento fallido)."""


def sin_usuarios(db: Session) -> bool:
    """True si la instalación no tiene ningún usuario (falta el alta inicial)."""
    return (db.query(func.count(Usuario.id)).scalar() or 0) == 0


def crear_primer_admin(
    db: Session, codigo_alta: str, nombre: str, email: str, password: str
) -> Usuario:
    """Crea el primer administrador validando el código de alta firmado.

    Quien llama ya comprobó que la instalación está vacía. Deja pasar
    `LlavePublicaNoDisponible` (fail-secure) para que el router la traduzca.
    """
    email = email.strip().lower()
    if not _EMAIL_RE.match(email):
        raise DatoInvalido(MSJ_EMAIL_INVALIDO)

    resultado = verificar_alta_para_maquina(codigo_alta, cliente_id_actual(db))
    if not resultado.valido:
        raise DatoInvalido(f"Código de alta rechazado: {resultado.motivo}")

    # Instalación REMOTA: el proveedor puede fijar el identificador del comercio
    # dentro del código (no hace falta correr configurar_cliente.py).
    if resultado.cliente_id:
        if not _CLIENTE_ID_RE.match(resultado.cliente_id):
            raise DatoInvalido(
                "Código de alta rechazado: el identificador del comercio no es válido."
            )
        lic = _get_o_crear(db)
        lic.cliente_id = resultado.cliente_id
        lic.actualizado_en = now_utc()

    usuario = Usuario(
        email=email,
        nombre_completo=nombre.strip(),
        password_hash=hash_password(password),
        rol="admin",
        # El rubro lo fija el proveedor dentro del código firmado.
        rubro=normalizar_rubro(resultado.rubro),
        activo=True,
    )
    db.add(usuario)
    try:
        db.commit()
    except IntegrityError:
        db.rollback()
        raise Conflicto(MSJ_YA_CONFIGURADA)
    db.refresh(usuario)
    return usuario


def recuperar_contrasena(db: Session, codigo: str, email: str, password: str) -> Usuario:
    """Pone una contraseña nueva a un administrador con un código `VXR` firmado.

    Lanza `RecuperacionRechazada` ante cualquier motivo de rechazo (el router
    lo cuenta como intento fallido) y deja pasar `LlavePublicaNoDisponible`.
    """
    email = email.strip().lower()
    if not _EMAIL_RE.match(email):
        raise RecuperacionRechazada(MSJ_EMAIL_INVALIDO)

    res = verificar_recuperacion_para_maquina(codigo, cliente_id_actual(db))
    if not res.valido:
        raise RecuperacionRechazada(f"Código de recuperación rechazado: {res.motivo}")
    if res.vence < now_utc().date():
        raise RecuperacionRechazada("El código de recuperación venció. Pedí uno nuevo.")

    lic = _get_o_crear(db)
    if res.serie <= int(lic.ultimo_serial_rec or 0):
        raise RecuperacionRechazada(
            "Ese código ya se usó o es más viejo que el último aplicado."
        )
    if res.email and res.email != email:
        raise RecuperacionRechazada("El código no corresponde a ese usuario.")

    usuario = db.query(Usuario).filter(Usuario.email == email).first()
    # Solo cuentas de administrador, y sin revelar si el correo existe.
    if usuario is None or usuario.rol != "admin":
        raise RecuperacionRechazada("No se pudo aplicar el código para ese usuario.")

    usuario.password_hash = hash_password(password)
    usuario.activo = True
    lic.ultimo_serial_rec = res.serie
    db.commit()
    return usuario
