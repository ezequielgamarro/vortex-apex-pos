"""Módulo 6 — Router de licencia (estado + huella + activación por código firmado).

Endpoints:
  GET  /licencia/estado   -> estado actual (público autenticado; lo consulta el
                             frontend para decidir si mostrar la pantalla de
                             bloqueo). Fuerza/persiste el ping de hora.
  GET  /licencia/huella   -> huella de ESTA máquina (para mostrarla al cliente y
                             que se la envíe al proveedor).
  POST /licencia/activar  -> activa/renueva con un CÓDIGO FIRMADO por el
                             proveedor. Verifica con la llave pública Ed25519.

MODELO DE SEGURIDAD (Etapa 2 — código firmado):
  Ya NO existe una "clave de activación" compartida ni el cliente elige su
  fecha. El proveedor firma un código ligado a la huella de esta máquina y a una
  fecha de vencimiento; el POS solo VERIFICA. Esto elimina el agujero previo
  (el cliente con la clave se auto-extendía). Ver `app/services/licencia_firma.py`.
"""
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.config import settings
from app.database import get_db
from app.dependencies import get_current_user, UsuarioActual
from app.services.licencia_firma import (
    LlavePublicaNoDisponible,
    calcular_huella,
)
from app.services.licencia_service import activar_con_codigo, cliente_id_actual, evaluar

router = APIRouter(prefix="/licencia", tags=["Licencia"])


class LicenciaEstadoOut(BaseModel):
    cliente_id: str
    estado: str
    bloqueada: bool
    fecha_actual: datetime
    fuente_hora: str
    fecha_vencimiento: datetime | None
    dias_restantes: int | None
    mensaje: str
    # Datos de contacto para regularizar (los define el SuperAdmin/comercio).
    contacto: str = ""


class HuellaOut(BaseModel):
    """Huella de la máquina: la muestra el POS y el cliente la envía al proveedor."""

    cliente_id: str
    huella: str


class ActivarLicenciaIn(BaseModel):
    # Código firmado por el proveedor (formato VX1.<payload>.<firma>).
    codigo_firmado: str = Field(..., min_length=10)


def _estado_out(est, mensaje: str | None = None) -> LicenciaEstadoOut:
    """Serializa el estado de licencia al contrato HTTP (DRY)."""
    return LicenciaEstadoOut(
        cliente_id=est.cliente_id,
        estado=est.estado,
        bloqueada=est.bloqueada,
        fecha_actual=est.fecha_actual,
        fuente_hora=est.fuente_hora,
        fecha_vencimiento=est.fecha_vencimiento,
        dias_restantes=est.dias_restantes,
        mensaje=mensaje if mensaje is not None else est.mensaje,
        contacto=getattr(settings, "LICENCIA_CONTACTO", "") or "",
    )


@router.get("/estado", response_model=LicenciaEstadoOut, summary="Estado de la licencia")
def estado_licencia(
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Devuelve el estado de la licencia y refuerza el anti-trampas (ping)."""
    est = evaluar(db, persistir_ping=True)
    return _estado_out(est)


@router.get(
    "/huella",
    response_model=HuellaOut,
    summary="Huella de esta máquina (para solicitar activación)",
)
def huella_maquina(
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Devuelve la huella de ESTA máquina según el `cliente_id` de la licencia.

    El cliente la COPIA y se la envía al proveedor (WhatsApp) para que este
    firme una licencia a su medida. La huella no es secreta: sin la firma del
    proveedor no activa nada.
    """
    cid = cliente_id_actual(db)
    return HuellaOut(cliente_id=cid, huella=calcular_huella(cid))


@router.post(
    "/activar",
    response_model=LicenciaEstadoOut,
    summary="Activar/renovar licencia con un código firmado",
)
def activar_licencia(
    data: ActivarLicenciaIn,
    usuario: UsuarioActual = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Activa o renueva la licencia a partir de un CÓDIGO FIRMADO.

    Requiere ser admin. El código debe haber sido emitido por el proveedor
    (firma Ed25519 válida), ser para ESTA máquina (huella) y contener la fecha
    de vencimiento. NO se confía en datos que ingrese el usuario.

    Fail-secure: si falta la llave pública o el código no es válido, se rechaza.
    """
    if usuario.rol != "admin":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo un administrador puede activar la licencia.",
        )

    try:
        est, mensaje = activar_con_codigo(db, data.codigo_firmado)
    except LlavePublicaNoDisponible:
        # Fail-secure: sin llave pública no se puede verificar nada.
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=(
                "Esta instalación no tiene la llave de verificación del "
                "proveedor. Contactá al soporte para completar la instalación."
            ),
        )
    return _estado_out(est, mensaje=mensaje)
