# Licencia (demo period, expiry block screen and activation)

The licence system decides whether the POS can write data: a fresh install runs a 30-day demo, and an expired or suspended licence redirects every page to `bloqueo.html`, where an admin can paste a signed code to reactivate.

## Sub-features

- Demo licence: on first `GET /api/licencia/estado` (or any evaluation) the backend creates the singleton row in `licencia` with `cliente_id='demo'`, `estado='activa'`, `dias_gracia=3` and `fecha_vencimiento = install date + 30 days` (`DIAS_DEMO` in `app/services/licencia_service.py`). The install date is anchored in `instalacion.json` outside the DB, so deleting the DB does not give another demo.
- States (`estado`): `activa`, `por_vencer` (<= 7 days left), `gracia` (expired but within grace, still operates), `vencida` (blocked), `suspendida` (blocked manually). `bloqueada` is true for `vencida`/`suspendida`.
- Proactive banner in every guarded page (`guard.js`): for `por_vencer`/`gracia` a banner is inserted at the top of `<main>` ("Aviso: Tu licencia vencerá en N día(s)." / "Atención: Tu licencia está vencida (período de gracia)...") with a close button (`data-cerrar-aviso`, aria-label "Cerrar").
- Entry guard: if `/api/licencia/estado` says `bloqueada === true` or `estado === 'vencida'`, `guard.js` does `location.replace('bloqueo.html')`.
- Write block: `LicenciaMiddleware` returns HTTP 402 `{"detail":..., "codigo":"LICENCIA_VENCIDA"}` for POST/PUT/PATCH/DELETE on `/ventas`, `/arqueo`, `/productos`, `/clientes`, `/categorias`. Reads (GET), login, `/auth/*` and `/licencia/*` are never blocked. `api.js` turns a 402 into a `licencia-vencida` event and a redirect to `bloqueo.html` (without clearing the session).
- Block screen `bloqueo.html` ("Licencia vencida"): message `#bloqueo-mensaje`, contact `#bloqueo-contacto`, logout `#btn-logout` ("Cerrar Sesión"), full-data export `#btn-descargar-datos` ("Descargar todos mis datos (Excel)", admin only), admin panel `#activacion-panel` with machine fingerprint `#licencia-huella` + `#btn-copiar-huella` ("Copiar"), `#licencia-codigo` textarea, `#btn-activar` ("Activar Licencia"), result `#activacion-error` / `#activacion-success`, optional `#btn-whatsapp`.
- Endpoints: `GET /api/licencia/estado`, `GET /api/licencia/huella`, `POST /api/licencia/activar` body `{codigo_firmado}` (admin only, verifies Ed25519 signature, anti-replay by serial).

## How to get to it (user POV)

1. Normal case: you never see it. After login every page calls `GET /api/licencia/estado` through `guard.js`; with a valid demo the page just loads (and shows a yellow banner during the last 7 days).
2. Expired/suspended: any page redirects to `http://127.0.0.1:8000/bloqueo.html`; you can also open it directly while logged in (no guard blocks it; it needs a token only for the API calls).
3. There is NO licence section in `configuracion.html` (that page only has "Datos del negocio": `#form-negocio`, `#neg-nombre`, `#btn-neg-guardar`, ticket preview). The only UI for activation is `bloqueo.html`.
4. Session: JWT in `localStorage.token`, role in `localStorage.rol` (`bloqueo.js` reads `rol` to decide whether to show the admin panel and the export button). No sessionStorage.

## Driving it with chrome-devtools MCP

A. Fresh install (demo of 30 days) is active:

1. Log in (`http://127.0.0.1:8000/login.html`, `#login-email`, `#login-password`, "Iniciar Sesión") as admin.
2. `evaluate_script`: `fetch('/api/licencia/estado',{headers:{Authorization:'Bearer '+localStorage.token}}).then(r=>r.json())`.
3. Expect `cliente_id:"demo"`, `estado:"activa"` (or `por_vencer` if <= 7 days remain), `bloqueada:false`, `dias_restantes` about 30 on day 0, `mensaje:"Licencia activa."`. `navigate_page` to `http://127.0.0.1:8000/pos.html` and confirm the page loads (no redirect to `bloqueo.html`).

Proof A: `estado` JSON as above; SQLite shows the demo row:

```
app/.venv/Scripts/python.exe -c "import sqlite3; c=sqlite3.connect('.verify/run/data/pos_local.db'); print(c.execute('select cliente_id,estado,fecha_vencimiento,dias_gracia,codigo_activacion from licencia').fetchall())"
```

Expect `('demo','activa',<install date + 30 days>,3,None)`.

B. Block screen (force a block, then restore):

1. Suspend the licence in the DB: `app/.venv/Scripts/python.exe -c "import sqlite3; c=sqlite3.connect('.verify/run/data/pos_local.db'); c.execute(\"update licencia set estado='suspendida'\"); c.commit()"` (the API re-reads the DB on every call, no restart needed).
2. `navigate_page` to `http://127.0.0.1:8000/pos.html`. `wait_for` text "Licencia vencida". Expect the URL to end in `bloqueo.html`. `take_snapshot`: `#bloqueo-mensaje` = "Licencia suspendida por el administrador del sistema.", `#activacion-panel` visible for admin with `#licencia-huella` filled (a hash, not "(no disponible)"). `take_screenshot`.
3. Verify the write block: `evaluate_script` `fetch('/api/categorias',{method:'POST',headers:{'Content-Type':'application/json',Authorization:'Bearer '+localStorage.token},body:JSON.stringify({nombre:'x'})}).then(async r=>[r.status,await r.json()])`. Expect `[402, {detail:..., codigo:'LICENCIA_VENCIDA'}]`; while a GET such as `/api/productos` still returns 200.
4. Invalid code path: `fill` `#licencia-codigo` with `VX1.invalid.invalid`; `click` "Activar Licencia". `wait_for` the red message in `#activacion-error` (text starts with "Código de activación rechazado"). `list_network_requests` -> `POST /api/licencia/activar` 400. (An empty textarea gives the client-side message "Pegá el código de activación recibido.".)
5. Restore: `app/.venv/Scripts/python.exe -c "import sqlite3; c=sqlite3.connect('.verify/run/data/pos_local.db'); c.execute(\"update licencia set estado='activa'\"); c.commit()"`, then `navigate_page` to `pos.html` again and confirm it loads.

Proof B: browser URL is `bloqueo.html` with the "Licencia vencida" heading and the 402 response for the write; side effect: `GET /api/licencia/estado` returns `bloqueada:true, estado:"suspendida"` while suspended and back to `bloqueada:false` after the restore; SQLite `select estado from licencia` shows `suspendida` then `activa`. A valid activation (needs a code signed by the provider for this machine's huella) is not reproducible in verification; if one is available the success state is `#activacion-success` = "Licencia activada con éxito. Redirigiendo..." then redirect to `pos.html`, and `licencia.codigo_activacion` / `ultimo_serial` become non-null.

## Gotchas

- The demo clock starts at the FIRST install, anchored in `instalacion.json` (in the data dir, see `_dir_datos()` in `licencia_service.py`), not at DB creation. Deleting `pos_local.db` alone does not restart the 30 days; a tampered anchor makes the demo already expired (treated as -365 days). With a fresh `.verify/run/data` directory both files are new, so the demo is full.
- Do not rely on waiting for natural expiry; to simulate expiry you can instead set `fecha_vencimiento` in the past (`update licencia set fecha_vencimiento='2020-01-01 00:00:00', dias_gracia=0`) when no signed code is stored, but this was not run. Restore the original value afterwards. If `codigo_activacion` is set, the signed code overrides these columns.
- Time source: `evaluar` uses `resolver_fecha_actual` (external time, cache, local delta or local clock; see `fuente_hora`). Moving the system clock does not reliably simulate expiry.
- Failure of the licence check itself is tolerated for some hours; after that writes are blocked (`HORAS_TOLERANCIA_FALLO`).
- `bloqueo.js` only shows the admin panel when `localStorage.rol === 'admin'`; a cashier sees only the message, logout button and (hidden) export button.
- `POST /api/licencia/activar` needs the provider public key file `app/licencia_public.key`; without it the API answers 503 (shown in `#activacion-error`). Not verified that the key is present in the verification run.
- `window.WHATSAPP_PROVEEDOR` (from `services/config.js`) controls whether `#btn-whatsapp` shows; its value was not checked.
- Suspending the licence also bounces the 402 on caja/inventario writes (see `caja.md`, `inventario.md`, `venta-pos.md`); always restore `estado='activa'` before running those checks.
- `#btn-copiar-huella` uses `navigator.clipboard`; may be denied in headless Chrome (falls back to `execCommand('copy')`), so assert on the input value `#licencia-huella`, not the clipboard.
- The `configuracion.html` page is admin-only (`guard.js` `RUTAS_SOLO_ADMIN`) and has no licence UI; do not look for one there.

## Proven run 2026-12-08

Evidence `.verify/evidence/20261208-licencia/`. Part A: demo `estado:"activa"`, `bloqueada:false`, `dias_restantes:29` on day 0 (floor of 29.99, not 30), DB `('demo','activa','2027-01-07 ...',3,None)`. Part B as written: suspend → `pos.html` redirects to `bloqueo.html`; `POST /api/categorias` 402 `LICENCIA_VENCIDA` while `GET /api/productos` 200; invalid code → `POST /api/licencia/activar` 400 with "Código de activación rechazado: Firma inválida: el código no fue emitido por Vortex." (the public key IS present: it is the throwaway key from launch.py); restore → `pos.html` loads.

- The heading says "Licencia vencida" and the title "Licencia Expirada" even when the state is `suspendida`; only `#bloqueo-mensaje` tells the real reason.
- The huella textbox on `bloqueo.html` has no accessible name (snapshot shows a bare `textbox readonly`); locate it as `#licencia-huella`.
- `#btn-whatsapp` ("Enviar huella por WhatsApp") is visible in this build.
