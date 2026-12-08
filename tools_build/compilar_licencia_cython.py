"""Compila con Cython los módulos CRÍTICOS de licencia a extensión nativa
(.pyd en Windows), para que el backend empaquetado no quede como bytecode
Python plano (legible con un descompilador estándar como uncompyle6/decompyle3
sobre lo que extrae pyinstxtractor).

QUÉ SE COMPILA (y por qué solo esto):
  - app/services/licencia_firma.py   (firma y verificación Ed25519)
  - app/services/licencia_service.py (evaluación de estado, el agujero cerrado)

  Son los dos módulos con la lógica real de licenciamiento: la firma, la
  verificación y la decisión de si una licencia es válida. El router y el
  middleware de licencia (`app/routers/licencia.py`,
  `app/middleware/licencia.py`) quedan en Python puro a propósito: son capas
  finas que solo llaman a estos dos módulos, y compilar código de FastAPI con
  Cython es frágil (puede romper la introspección de rutas/Pydantic al
  arrancar). El beneficio de compilarlos también sería chico frente al riesgo.

CUÁNDO CORRE:
  Antes de `npm run build:backend` (lo llama `npm run build:cython`, que a su
  vez corre `tools_build/compilar_licencia_cython.bat` con el entorno de
  Visual Studio ya armado). `pos-backend.spec` usa el resultado si existe; si
  no corriste este paso, el build sigue igual que siempre, en Python puro.

REQUIERE:
  - El paquete `cython` en el venv del backend (`app/.venv`).
  - Un compilador de C compatible con esta build de Python. En Windows:
    "Build Tools for Visual Studio" con el workload "Desktop development with
    C++" (componente Microsoft.VisualStudio.Component.VC.Tools.x86.x64).
    El .bat que llama a este script arma el entorno (vcvars64.bat) antes de
    invocarlo; correr este .py suelto sin ese entorno va a fallar al compilar.

ESTO NO ES OFUSCACIÓN A PRUEBA DE TODO: alguien con conocimientos de
ingeniería inversa de binarios puede igual desensamblar la extensión nativa.
Es un endurecimiento "básico", pensado para que no alcance con abrir el .exe
en un descompilador de Python y leer el código en texto plano, como pasaba
antes con el backend sin compilar.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
BUILD_DIR = ROOT / "build" / "cython_licencia"

MODULOS = [
    "app/services/licencia_firma.py",
    "app/services/licencia_service.py",
]


def main() -> int:
    try:
        from Cython.Build import cythonize
    except ImportError:
        print("ERROR: falta el paquete 'cython' en el venv del backend.")
        print(r"  Instalalo con: app\.venv\Scripts\pip install cython")
        return 1

    try:
        from setuptools import Distribution, Extension
        from setuptools.command.build_ext import build_ext
    except ImportError:
        print("ERROR: falta 'setuptools' en el venv del backend.")
        return 1

    faltantes = [m for m in MODULOS if not (ROOT / m).exists()]
    if faltantes:
        print(f"ERROR: no se encontraron estos módulos: {faltantes}")
        return 1

    import os

    os.chdir(ROOT)  # rutas relativas prolijas en build_dir/build_lib

    extensiones = []
    for ruta in MODULOS:
        nombre_modulo = ruta[:-3].replace("/", ".")  # app.services.licencia_firma
        extensiones.append(Extension(nombre_modulo, [ruta]))

    print(f"[cython] Compilando {len(extensiones)} módulo(s) de licencia...")
    ext_modules = cythonize(
        extensiones,
        language_level=3,
        build_dir=str(BUILD_DIR / "_c"),  # fuentes .c intermedias
        show_all_warnings=False,
    )

    dist = Distribution({"name": "vortex_licencia_native", "ext_modules": ext_modules})
    cmd = build_ext(dist)
    cmd.build_lib = str(BUILD_DIR)
    cmd.inplace = False
    cmd.ensure_finalized()
    cmd.run()

    print("\n[cython] OK. Extensiones generadas en:")
    print(f"  {BUILD_DIR}")
    encontradas = list(BUILD_DIR.rglob("*.pyd")) + list(BUILD_DIR.rglob("*.so"))
    if len(encontradas) != len(MODULOS):
        print(
            f"ERROR: se esperaban {len(MODULOS)} archivos compilados y se "
            f"generaron {len(encontradas)}. Revisá la salida de arriba."
        )
        return 1
    for f in encontradas:
        print(f"  - {f.relative_to(BUILD_DIR)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
