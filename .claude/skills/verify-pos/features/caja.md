# Caja (cash register: open and close a shift)

Page `caja.html` ("Control de Caja") lets a user open a shift with an initial float, register manual cash movements and close the shift with a two-step count.

## Sub-features

- Open cash register: `#btn-abrir` -> modal `#modal-abrir` (`#monto-inicial`, `#obs-apertura`, submit "Abrir caja") -> `POST /api/arqueo/abrir`.
- Live summary panel: `#fin-inicial`, `#fin-ventas`, `#fin-ingresos`, `#fin-egresos`, `#fin-esperado`, `#texto-ecuacion`, movements table `#movimientos-tabla` -> `GET /api/arqueo/resumen` (auto-refresh every 20 s while open; 409 means closed).
- Status indicator: `#texto-estado` reads "Abierta" / "Cerrada".
- Manual movement: `#btn-movimiento` ("Registrar movimiento") -> `#modal-movimiento` (`#mov-tipo`, `#mov-monto`, `#mov-metodo`, `#mov-concepto`, submit "Registrar") -> `POST /api/arqueo/movimiento`.
- Close in two steps: `#btn-cerrar` ("Cerrar caja") -> `#modal-cerrar` (`#cc-esperado`, `#monto-real`, `#obs-cierre`, live `#cc-diff`, button `#btn-cc-siguiente` "Ver resumen y confirmar") -> `#modal-cierre-confirm` (`#resumen-cierre-tabla`, `#cierre-confirm-diff`, submit "Confirmar cierre del turno") -> `POST /api/arqueo/cerrar`.
- History of closed shifts lives in `historial-cajas.html` (`GET /api/arqueo/historial`); not covered here.

## How to get to it (user POV)

1. Open `http://127.0.0.1:8000/login.html`, log in (`#login-email`, `#login-password`, submit "Iniciar Sesión"). Admin lands on `reportes.html`, cashier on `pos.html`.
2. Click "Control de Caja" in the sidebar (`#sidebar-menu`, href `caja.html`), or navigate straight to `http://127.0.0.1:8000/caja.html`.
3. Session: the JWT is stored in `localStorage` key `token` (also `user` as JSON and `rol`) by `frontend/services/auth.js`; `api.js` sends it as `Authorization: Bearer`. Not sessionStorage. `guard.js` redirects to `login.html` if `token` is missing.
4. Each user has their own shift (`arqueo.usuario_id`); a cashier only sees their own, an admin can see all.

## Driving it with chrome-devtools MCP

Precondition: logged in (localStorage `token` set) and the user has no open shift (otherwise `#btn-abrir` is hidden and `#btn-movimiento`/`#btn-cerrar` are visible).

1. `navigate_page` to `http://127.0.0.1:8000/caja.html`. `wait_for` text "Control de Caja" (or `#texto-estado`).
2. `take_snapshot`. Confirm `#texto-estado` = "Cerrada" and the button "Abrir caja" (`#btn-abrir`) is visible; `#texto-ecuacion` says "La caja está cerrada. Abre un turno para comenzar."
3. `click` "Abrir caja". `wait_for` the modal (`#modal-abrir`, field `#monto-inicial`).
4. `fill` `#monto-inicial` with `1000`; `fill` `#obs-apertura` with `verify open`. `click` submit "Abrir caja" (inside `#form-abrir`).
5. `wait_for` text "Abierta". `take_snapshot`: `#fin-inicial` shows `$1.000` (es-CL CLP format), `#fin-esperado` `$1.000`, `#btn-abrir` hidden, "Registrar movimiento" and "Cerrar caja" visible. `list_network_requests` -> `POST /api/arqueo/abrir` 201 then `GET /api/arqueo/resumen` 200.
6. Optional movement: `click` "Registrar movimiento"; `fill` `#mov-monto` `200`, `#mov-concepto` `verify egreso`; choose `#mov-tipo` = `egreso`, `#mov-metodo` = `efectivo` (use `fill` on the select with the option value); `click` "Registrar". `wait_for` the row text "verify egreso". Expect `POST /api/arqueo/movimiento` 201 and `#fin-egresos` `-$200`, `#fin-esperado` `$800`.
7. Close: `click` "Cerrar caja". `wait_for` `#modal-cerrar`. `fill` `#monto-real` with the exact value shown in `#cc-esperado` (e.g. `800`); `#cc-diff` should read "Cuadre exacto (sin diferencia)". `click` "Ver resumen y confirmar" (`#btn-cc-siguiente`). `wait_for` "Confirmar cierre del turno". `take_screenshot` of the summary.
8. `click` "Confirmar cierre del turno". `wait_for` "Cerrada". `list_network_requests` -> `POST /api/arqueo/cerrar` 200.

Proof: UI shows `#texto-estado` = "Cerrada" and "Abrir caja" visible again; side effect: `GET /api/arqueo/activo` returns `null` (run `fetch('/api/arqueo/activo',{headers:{Authorization:'Bearer '+localStorage.token}}).then(r=>r.json())` via `evaluate_script`), and SQLite row is closed:

```
app/.venv/Scripts/python.exe -c "import sqlite3; c=sqlite3.connect('.verify/run/data/pos_local.db'); print(c.execute('select id,estado,monto_inicial,monto_esperado,monto_real,diferencia,fecha_cierre from arqueo order by fecha_apertura desc limit 1').fetchall()); print(c.execute('select tipo,monto,concepto,metodo_pago from arqueo_movimientos order by fecha desc limit 3').fetchall())"
```

Expect `estado='cerrado'`, `monto_real` = counted value, `diferencia` = 0 (or the intended gap), `fecha_cierre` not null. After step 5 (before closing) the same query shows `estado='abierto'` and `monto_inicial=1000`.

## Gotchas

- Only one open shift per user: a second `POST /api/arqueo/abrir` returns 409 "Ya tienes una caja abierta..." (shown as a toast "Error: ..."). Leave the shift closed at the end of the check so POS/venta tests start clean.
- The `#mov-metodo` select offers "Mixto" (`value="mixto"`), but the backend schema (`app/schemas/arqueo.py` `IngresoEgresoCreate.metodo_pago`) only accepts `efectivo|tarjeta|transferencia|otro`; choosing "Mixto" yields a 422. Use `efectivo`. (Also there is no "otro" option in the UI.) Unconfirmed whether this is intentional.
- Only `efectivo` sales feed the expected total (`ventas_efectivo`); card/transfer/credit sales are listed separately. A manual `egreso` is subtracted regardless of `metodo_pago`.
- Money is rendered with `Intl.NumberFormat('es-CL','CLP')`: `$1.000`, no decimals. Do not assert on `1,000.00`.
- Inputs are `type=number`; with `fill` use plain digits. `#monto-real` is required: empty value does not submit step 1 (the step-1 button is `type=button`, so empty counts as 0 silently in `prepararConfirmacion`).
- Modals close with `data-close` buttons (`modal-close.js`); the open state is the class `hidden` removed / `flex` added, so prefer `wait_for` on visible text over checking DOM presence.
- Closing within the same second as a sale can interact with the window filter (`fecha <= fecha_cierre`); do the sale first, then close.
- 402 from the licence middleware (writes to `/arqueo`) redirects to `bloqueo.html`; see `licencia.md`.
- No `aria-label` on the action buttons; locate by id or visible text. `take_snapshot` uids change per snapshot.

## Proven run 2026-12-08

Evidence `.verify/evidence/20261208-caja/`. Opened with $1.000 (`POST /api/arqueo/abrir` 201), egreso $200 efectivo (`POST /api/arqueo/movimiento` 201), after one $2.400 cash sale (see `venta-pos.md`) the expected total was $3.200; closed counting $3.100 → "Faltante $100" (`POST /api/arqueo/cerrar` 200). DB: `('cerrado', 1000, 3200, 3100, -100, <fecha_cierre>)`. A `GET /api/arqueo/resumen` 409 on page load while closed is expected (console shows it as an error).

Confirmed bugs (diagnosed only, not fixed):
- **"Mixto" in `#mov-metodo` → 422.** Body `{"metodo_pago":"mixto"}`; the toast shows the raw pydantic text "Error: String should match pattern '^(efectivo|tarjeta|transferencia|otro)$'" and the modal stays open. Screenshot `02-mixto-422.png`, response `03-mixto-422-respuesta.network-response`.
- **`#texto-ecuacion` ignores manual movements:** with an egreso of $200 it reads "$1.000 (inicial) + $0 (ventas efectivo) = $800 (total esperado)"; the numbers do not add up. The cards and the close summary are right.
- **Times shown in UTC:** the DB stores naive UTC (`13:44`) and the movements table shows "08-12-2026, 01:44 p. m." while local time was 10:44 (UTC-3). The sale folio uses local time (`V-20261208104500-...`), so they disagree.
- Format inconsistency: card "Egresos manuales" shows `$-200`, the table `-$200`.
- **Manual movements count as cash regardless of method (from code, not driven yet):** `app/routers/arqueo.py:151-158` sums every `ingreso`/`egreso` into `ingresos_manuales`/`egresos_manuales`, and the expected total adds them, ignoring `metodo_pago`. A manual `ingreso` by `tarjeta` would raise "Total esperado en caja". Next run: register a tarjeta ingreso and check `#fin-esperado`.
- Since 2026-12-08: breadcrumb "Inicio" / "Caja" in the topbar and `h1` "Control de caja" (lower-case c); `wait_for` "Control de Caja" still matches the sidebar link. A cash `egreso` larger than the cash in the drawer is rejected with 400 "No hay suficiente efectivo en caja: hay $1.000 y el egreso es de $5.000." (toast "Error: ..."), proven in `.verify/evidence/20261208-212552-recorrido-usuario/`.
