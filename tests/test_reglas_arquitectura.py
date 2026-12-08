"""Reglas de arquitectura que ponen el CI en rojo (no tocan la base ni la red).

Bajan a prueba automática lo que antes era criterio escrito:
  - Capas del backend: `services` no conoce HTTP ni routers; `models`/`schemas`
    no dependen de capas de arriba (inversión de dependencias, SOLID "D").
  - Frontend: solo `api.js` habla con el backend; los flujos previos al login
    que hoy usan `fetch` directo quedan congelados en una lista (no crece).
  - Electron: el renderer queda aislado (contextIsolation, sandbox, sin Node)
    y el preload expone solo funciones puntuales por contextBridge.

Reglas en modo aviso (no rompen el CI, ver pendiente en el vault):
  - Routers que consultan la base directo en vez de delegar en un servicio.
"""

import ast
import re
import warnings
from pathlib import Path

RAIZ = Path(__file__).resolve().parent.parent
APP = RAIZ / "app"
FRONT = RAIZ / "frontend" / "services"
ELECTRON = RAIZ / "electron"


def _imports(archivo: Path) -> list[tuple[int, str]]:
    """(línea, módulo) de cada import del archivo, resolviendo los relativos."""
    arbol = ast.parse(archivo.read_text(encoding="utf-8"), filename=str(archivo))
    paquete = ".".join(archivo.relative_to(RAIZ).with_suffix("").parts[:-1])
    salida = []
    for nodo in ast.walk(arbol):
        if isinstance(nodo, ast.Import):
            salida += [(nodo.lineno, a.name) for a in nodo.names]
        elif isinstance(nodo, ast.ImportFrom):
            base = nodo.module or ""
            if nodo.level:
                partes = paquete.split(".")
                partes = partes[: len(partes) - (nodo.level - 1)]
                base = ".".join(partes + ([base] if base else []))
            salida.append((nodo.lineno, base))
    return salida


def _violaciones_de_capa(carpeta: str, prohibidos: tuple[str, ...]) -> list[str]:
    malas = []
    for archivo in sorted((APP / carpeta).rglob("*.py")):
        for linea, modulo in _imports(archivo):
            if any(modulo == p or modulo.startswith(p + ".") for p in prohibidos):
                malas.append(f"{archivo.relative_to(RAIZ)}:{linea} importa {modulo}")
    return malas


# ---------------------------------------------------------------- backend ---
def test_services_no_conocen_http_ni_routers():
    """La lógica de negocio no depende de FastAPI: se prueba y reutiliza sola.

    Si un servicio necesita avisar un error, que lance una excepción propia y
    el router la traduzca a HTTPException.
    """
    malas = _violaciones_de_capa(
        "services", ("fastapi", "starlette", "app.routers", "app.middleware", "app.main")
    )
    assert not malas, "\n".join(malas)


def test_models_y_schemas_no_dependen_de_capas_de_arriba():
    prohibidos = ("app.routers", "app.services", "app.middleware", "app.main")
    malas = _violaciones_de_capa("models", prohibidos) + _violaciones_de_capa(
        "schemas", prohibidos
    )
    assert not malas, "\n".join(malas)


_ACCESO_DB = re.compile(r"\bdb\.(query|add|add_all|delete|commit|execute|scalar|scalars|get)\(")


def test_aviso_routers_con_acceso_directo_a_la_base():
    """AVISO (no falla): los routers deberían delegar el acceso a datos.

    Hoy todos los routers consultan la base directo. Migrarlos es un refactor
    aparte; mientras tanto el total se informa en cada corrida para que no
    crezca sin que se note.
    """
    conteo = {
        f.name: len(_ACCESO_DB.findall(f.read_text(encoding="utf-8")))
        for f in sorted((APP / "routers").glob("*.py"))
    }
    total = sum(conteo.values())
    if total:
        detalle = ", ".join(f"{k}={v}" for k, v in conteo.items() if v)
        warnings.warn(f"routers con acceso directo a la base: {total} ({detalle})")


# --------------------------------------------------------------- frontend ---
# Flujos que corren ANTES de tener sesión (o que la validan) y hoy llaman a
# fetch directo. Congelados: no se agregan archivos. Al migrarlos a api.js,
# sacarlos de acá.
_FETCH_PERMITIDO = {"api.js", "auth.js", "guard.js", "recuperar.js", "setup.js"}
_FETCH = re.compile(r"\b(fetch|XMLHttpRequest)\s*\(|new\s+XMLHttpRequest\b")


def test_frontend_solo_api_js_habla_con_el_backend():
    malas = []
    for f in sorted(FRONT.glob("*.js")):
        if f.name in _FETCH_PERMITIDO:
            continue
        for n, linea in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if _FETCH.search(linea):
                malas.append(f"frontend/services/{f.name}:{n}")
    assert not malas, (
        "Usá las funciones de api.js en vez de fetch directo:\n" + "\n".join(malas)
    )


def test_lista_de_fetch_permitido_no_queda_vieja():
    """Si un archivo de la lista ya no usa fetch, se saca de la lista."""
    viejos = [
        nombre
        for nombre in sorted(_FETCH_PERMITIDO - {"api.js"})
        if not _FETCH.search((FRONT / nombre).read_text(encoding="utf-8"))
    ]
    assert not viejos, f"Sacá de _FETCH_PERMITIDO: {viejos}"


def test_frontend_no_usa_node_ni_ipc():
    """El renderer corre en sandbox: nada de require ni ipcRenderer."""
    patron = re.compile(r"\brequire\s*\(|\bipcRenderer\b|\bprocess\.versions\b")
    malas = [
        f"frontend/services/{f.name}:{n}"
        for f in sorted(FRONT.glob("*.js"))
        for n, linea in enumerate(f.read_text(encoding="utf-8").splitlines(), 1)
        if patron.search(linea)
    ]
    assert not malas, "\n".join(malas)


# --------------------------------------------------------------- electron ---
def test_ventana_electron_aislada():
    main = (ELECTRON / "main.js").read_text(encoding="utf-8")
    esperado = {
        "contextIsolation": "true",
        "nodeIntegration": "false",
        "sandbox": "true",
        "webSecurity": "true",
    }
    for clave, valor in esperado.items():
        hallados = re.findall(rf"\b{clave}\s*:\s*(\w+)", main)
        assert hallados, f"main.js no fija {clave} (debe ser {valor} explícito)"
        assert set(hallados) == {valor}, f"main.js: {clave} debe ser {valor}, hay {hallados}"
    assert not re.search(r"\b(nodeIntegrationInWorker|nodeIntegrationInSubFrames)\s*:\s*true", main)
    assert "enableRemoteModule" not in main


def test_preload_expone_solo_funciones_por_contextbridge():
    preload = (ELECTRON / "preload.js").read_text(encoding="utf-8")
    requeridos = re.findall(r"require\(\s*['\"]([^'\"]+)['\"]\s*\)", preload)
    assert requeridos == ["electron"], f"preload solo debe requerir 'electron': {requeridos}"
    assert "contextBridge.exposeInMainWorld" in preload
    # Nunca entregar el objeto ipcRenderer (o sus métodos sueltos) al renderer.
    assert not re.search(r":\s*ipcRenderer\s*[,}\n]", preload), "preload expone ipcRenderer entero"
    assert not re.search(r":\s*ipcRenderer\.(send|invoke|on)\s*[,}\n]", preload), (
        "preload expone un método de ipcRenderer sin envolver (canal libre)"
    )
