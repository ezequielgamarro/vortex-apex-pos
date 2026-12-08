"""Contraseñas (bcrypt) e identidad del SuperAdministrador.

Sin dependencias de HTTP: lo usan los servicios, el seed y `app.dependencies`
(que lo re-exporta para no romper imports existentes).
"""

import bcrypt

from app.config import settings

# ==========================================================================
# SUPERADMIN — Single Source of Truth (backend)
# --------------------------------------------------------------------------
# El sistema tiene UN único SuperAdministrador, identificado por este email
# canónico (creado por el seed/`crear_admin_si_hace_falta`). Es la autoridad
# que puede gestionar el rubro de los demás usuarios. El resto de los 'admin'
# son administradores estándar y NO pueden elegir rubro.
#
# IMPORTANTE (seguridad): la comparación se hace SIEMPRE contra el email
# autoritativo de la BD (vía `get_current_user`), nunca contra el payload ni
# el claim del JWT. El cliente no puede falsificar su identidad aquí.
#
# Se deriva de `settings.ADMIN_EMAIL` (configurable por entorno) con el
# fallback documentado; así, si una instalación personaliza el email del
# administrador semilla, el SuperAdmin sigue siendo el correcto sin tocar
# código. Definido una sola vez para evitar *magic strings* dispersos.
# ==========================================================================
SUPERADMIN_EMAIL_FALLBACK = "admin@pos.local"


def email_superadmin() -> str:
    """Email del SuperAdmin: config de entorno o el fallback documentado."""
    configurado = (settings.ADMIN_EMAIL or "").strip().lower()
    return configurado or SUPERADMIN_EMAIL_FALLBACK


def es_superadmin(email: str | None) -> bool:
    """¿El email corresponde al SuperAdministrador canónico?

    Comparación normalizada (trim + lower) para tolerar variaciones de caja
    sin relajar la identidad. Acepta None de forma segura (devuelve False).
    """
    if not email:
        return False
    return email.strip().lower() == email_superadmin()


# ========================= UTILIDADES DE SEGURIDAD ==========================

# Cost factor bcrypt: 12 rondas es un balance razonable seguridad/CPU en una
# app de escritorio. Para contraseñas con más de 72 bytes, se trunca a 72
# (límite intrínseco del algoritmo bcrypt) antes de procesar.
_BCRYPT_ROUNDS = 12


def _encode(password: str) -> bytes:
    """Codifica la contraseña a bytes y la trunca al límite de bcrypt (72 bytes)."""
    raw = password.encode("utf-8")
    return raw[:72]


def verificar_password(password_plano: str, password_hash: str) -> bool:
    """Verifica una contraseña en texto plano contra su hash bcrypt.

    `bcrypt.checkpw` realiza la comparación con timing seguro.
    Se envuelve en try/except porque un hash malformado lanza ValueError;
    ante eso, la verificación debe fallar (False), nunca lanzar.
    """
    try:
        return bcrypt.checkpw(_encode(password_plano), password_hash.encode("utf-8"))
    except ValueError:
        return False


def hash_password(password_plano: str) -> str:
    """Genera el hash bcrypt de una contraseña en texto plano."""
    salt = bcrypt.gensalt(rounds=_BCRYPT_ROUNDS)
    return bcrypt.hashpw(_encode(password_plano), salt).decode("utf-8")
