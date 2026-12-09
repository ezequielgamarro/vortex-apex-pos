"""Generador de licencias firmadas (herramienta PRIVADA del proveedor).

USO (en TU máquina, cada vez que un cliente te pide activar/renovar):
    python tools_licencia/generar_licencia.py

Flujo:
  1. El cliente te pasa su HUELLA (la ve en su POS) y su CLIENTE ID.
  2. Pegás la huella, la fecha de vencimiento y los días de gracia.
  3. El script FIRMA y te muestra el CÓDIGO para enviar por WhatsApp.

Solo funciona si existe tools_licencia/vortex_private.key (generala antes
con generar_claves.py).

SEGURIDAD:
  - Este script usa TU LLAVE PRIVADA. NO lo distribuyas.
  - NUNCA copies este archivo a la PC de un cliente.
"""

from __future__ import annotations

import csv
import sys
import time
from datetime import date, datetime, timedelta
from pathlib import Path

from cryptography.hazmat.primitives import serialization

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.services.licencia_firma import firmar_licencia, firmar_perpetua  # noqa: E402

DIR = Path(__file__).resolve().parent
RUTA_PRIVADA = DIR / "vortex_private.key"
# Registro LOCAL (solo en la PC del proveedor, ignorado por git) de cada
# código emitido: sirve para llevar la cuenta de reemisiones por cliente
# cuando cambia de PC. No es un control de seguridad, es administrativo.
RUTA_REGISTRO = DIR / "registro_emisiones.csv"
_COLUMNAS_REGISTRO = [
    "fecha_emision",
    "cliente_id",
    "huella",
    "tipo",
    "vence",
    "dias_gracia",
    "serie",
]


def _registrar_emision(cliente_id: str, huella: str, tipo: str, vence: str, gracia, serie) -> None:
    """Agrega una fila al registro local de emisiones (crea el archivo si falta)."""
    nuevo = not RUTA_REGISTRO.exists()
    try:
        with RUTA_REGISTRO.open("a", newline="", encoding="utf-8") as f:
            w = csv.writer(f)
            if nuevo:
                w.writerow(_COLUMNAS_REGISTRO)
            w.writerow(
                [
                    datetime.now().isoformat(timespec="seconds"),
                    cliente_id,
                    huella,
                    tipo,
                    vence,
                    gracia,
                    serie,
                ]
            )
    except OSError as exc:
        print(f"  ! No se pudo escribir el registro local ({RUTA_REGISTRO}): {exc}")


def _leer_texto(prompt: str, obligatorio: bool = True) -> str:
    """Pide un texto y valida que no esté vacío si es obligatorio."""
    while True:
        valor = input(prompt).strip()
        if valor or not obligatorio:
            return valor
        print("  ! Este dato es obligatorio.")


def _leer_fecha(prompt: str, por_defecto: date) -> date:
    """Pide una fecha AAAA-MM-DD; acepta Enter para usar la sugerida."""
    while True:
        crudo = input(f"{prompt} [{por_defecto.isoformat()}]: ").strip()
        if not crudo:
            return por_defecto
        try:
            return date.fromisoformat(crudo)
        except ValueError:
            print("  ! Formato inválido. Usá AAAA-MM-DD (ej: 2026-11-15).")


def main() -> None:
    if not RUTA_PRIVADA.exists():
        print("ERROR: no se encontró la llave privada en:")
        print(f"  {RUTA_PRIVADA}")
        print("Generala primero con: python tools_licencia/generar_claves.py")
        return

    private_key = serialization.load_pem_private_key(
        RUTA_PRIVADA.read_bytes(), password=None
    )

    print("\n" + "=" * 64)
    print("  GENERADOR DE LICENCIAS VORTEX  (uso interno)")
    print("=" * 64)
    print("  Tip: para probar, dejá todo y se usará una demo por 30 días.\n")

    # 1) Datos del cliente.
    huella = _leer_texto("  Huella del cliente (ej: POS-A8F299B1-DEMO): ")
    # El cliente_id se deduce de la huella (última parte) salvo que se indique.
    cliente_id = huella.split("-")[-1] if "-" in huella else huella
    cid_manual = _leer_texto(
        f"  Cliente ID [{cliente_id}]: ", obligatorio=False
    )
    if cid_manual:
        cliente_id = cid_manual

    # 2) Tipo de licencia.
    crudo_tipo = input(
        "  Tipo (1 = mensual/con vencimiento; 2 = PERPETUA, pago único) [1]: "
    ).strip()
    perpetua = crudo_tipo == "2"

    if perpetua:
        vence = None
        gracia = None
        serie = int(time.time())
        codigo = firmar_perpetua(
            private_key=private_key,
            cliente_id=cliente_id,
            huella=huella.upper(),
            serie=serie,
        )
    else:
        # 2b) Vigencia.
        sugerida = date.today() + timedelta(days=30)
        vence = _leer_fecha("  Vence el (AAAA-MM-DD)", sugerida)

        # 2c) Gracia.
        crudo_gracia = input("  Días de gracia [7]: ").strip()
        try:
            gracia = int(crudo_gracia) if crudo_gracia else 7
        except ValueError:
            gracia = 7

        # 2d) Formato. VX2 lleva un número de serie (la hora de emisión): el
        #    POS rechaza un código más viejo que el último aplicado, así un
        #    código viejo no se puede volver a usar. VX1 es el formato
        #    original (sin serie) y es el único que entienden las versiones
        #    del POS ANTERIORES a esta actualización.
        crudo_fmt = input("  Formato (2 = con serie, recomendado; 1 = original) [2]: ").strip()
        serie = None if crudo_fmt == "1" else int(time.time())

        codigo = firmar_licencia(
            private_key=private_key,
            cliente_id=cliente_id,
            huella=huella.upper(),
            fecha_vencimiento=vence,
            dias_gracia=gracia,
            serie=serie,
        )

    # 3) Mostrar el resultado para copiar y enviar.
    print("\n" + "=" * 64)
    print("  LICENCIA GENERADA" + (" (PERPETUA)" if perpetua else ""))
    print("=" * 64)
    print(f"  Cliente ID : {cliente_id}")
    print(f"  Huella     : {huella.upper()}")
    if perpetua:
        print("  Vence      : NUNCA (pago único)")
    else:
        print(f"  Vence      : {vence.isoformat()} (+{gracia} días de gracia)")
    print(f"  Emitida    : {datetime.now().isoformat(timespec='seconds')}")
    print()
    print("  --- CÓDIGO DE ACTIVACIÓN (enviar al cliente) ---")
    print(codigo)
    print("=" * 64)
    print("  Copiá el código y mandáselo al cliente por WhatsApp.")
    print("=" * 64 + "\n")

    # 4) Registro local (administrativo): cuenta de emisiones por cliente,
    #    útil para saber cuántas veces se reemitió por cambio de PC.
    _registrar_emision(
        cliente_id=cliente_id,
        huella=huella.upper(),
        tipo="perpetua" if perpetua else "mensual",
        vence="NUNCA" if perpetua else vence.isoformat(),
        gracia="" if perpetua else gracia,
        serie=serie,
    )
    print(f"  (Quedó registrado en: {RUTA_REGISTRO})\n")


if __name__ == "__main__":
    main()
