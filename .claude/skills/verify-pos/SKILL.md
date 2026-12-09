---
name: verify-pos
description: "Drive the real Vortex Apex POS (FastAPI backend serving the HTML/JS UI on 127.0.0.1:8000, wrapped by Electron) in an isolated throwaway install and capture proof. Use to prove a UI/API change works (signup, login, sales, cash register, inventory, licence) before telling the user it is done, or when asked to verify/run/screenshot the POS."
---

# verify-pos

Proves behavior of the POS the way a cashier/admin uses it: real backend, real UI, real SQLite, but in a **throwaway data dir** with a **throwaway signing key**. Never touches the repo's `pos_local.db`, `%APPDATA%`, the installed POS, or the vendor's real private key.

All paths are relative to the repo root. Python is always `app/.venv/Scripts/python.exe` (has every backend dependency; create it with `python -m venv app/.venv && app/.venv/Scripts/pip install -r app/requirements-dev.txt` if missing).

## Surface

- Primary: the web UI served by the backend (`frontend/*.html` + `frontend/services/*.js`), driven with the **chrome-devtools MCP** in an isolated browser context.
- Not covered here: the Electron shell (`electron/main.js`) only spawns `dist/pos-backend.exe` and loads `http://127.0.0.1:8000/login.html`; UI behavior is identical. Packaging/installer is out of scope (needs `npm run dist`).
- The API alone can be driven with `curl` against `http://127.0.0.1:8000/api/...` (Bearer token from `POST /api/auth/login`), but a proof of a user-facing feature must go through the UI.

## Isolation (read before launching)

`frontend/services/config.js` hard-codes `http://127.0.0.1:8000/api`, so the verification instance **must own port 8000** and only one instance can exist. Running the backend on another port (`POS_BACKEND_PORT`) does NOT isolate the UI: its `/api` calls still go to :8000, i.e. to whatever owns it (possibly the shop's real POS). Injecting `window.API_BASE_URL` with an init script does not help either: `config.js:61` overwrites it on every page load. If 8000 is taken (the user's installed POS, a dev server, a previous run), `launch.py` refuses. Do not kill what you did not start: tell the user to close the POS, or run `cleanup.py` if `doctor.py` says the owner is a previous verify-pos run.

## Launch

Run in the background (it blocks while serving):

```bash
app/.venv/Scripts/python.exe .claude/skills/verify-pos/scripts/launch.py > .verify/launch.log 2>&1
```

Then wait until ready (usable = migrations + seed done, uvicorn listening):

```bash
curl -s --retry 40 --retry-connrefused --retry-delay 1 http://127.0.0.1:8000/health   # {"status":"healthy"}
```

`.verify/launch.log` ends with `Application startup complete.` and shows `[seed] Base vacía ... Falta el alta inicial`. A fresh instance has **no users**: every journey starts with the signup (`features/alta-login.md`), which needs a code from `scripts/alta_code.py`. A fresh install runs in the **30-day demo licence**, so writes (sales, cash, catalog) are allowed.

## Doctor

```bash
app/.venv/Scripts/python.exe .claude/skills/verify-pos/scripts/doctor.py
```

Read-only. Checks `state.json`, that **our** pid owns :8000, `/health`, the scratch DB exists, and prints `/api/setup/estado`. Any `FAIL` line → do not drive; fix or cleanup first.

## Drive

chrome-devtools MCP, always in an isolated context so no cookies/localStorage leak between runs:

1. `new_page` url=`http://127.0.0.1:8000/` isolatedContext=`verify-pos` → redirects to `setup.html` (no users) or `login.html`.
2. `take_snapshot` and use the uids it returns; locate elements by their accessible names / ids listed in each feature file (e.g. `#setup-codigo`, `#login-email`, `#btn-cobrar`). Re-snapshot after every navigation.
3. `fill` / `click`, then `wait_for` a text that only exists in the expected end state.
4. To read state the UI shows (error banners, totals), `evaluate_script` reading the element's `innerText` — read-only; never call app functions or set values through JS.

Helpers (all print to stdout, exit non-zero on failure):

| Script | What |
|---|---|
| `scripts/launch.py` | Isolated instance on :8000 (see above). |
| `scripts/doctor.py` | Health/ownership check. |
| `scripts/alta_code.py [--rubro general]` | Prints a signup code valid only for this instance (signs the huella with the throwaway key). Fails if a user already exists. |
| `scripts/cleanup.py` | Kills our pid tree, deletes `.verify/run/`, keeps evidence. |

Side-effect checks go to the scratch DB `.verify/run/data/pos_local.db`:

```bash
app/.venv/Scripts/python.exe -c "import sqlite3; c=sqlite3.connect('.verify/run/data/pos_local.db'); print(c.execute('select id,email,rol from usuarios').fetchall())"
```

## Evidence

- Folder: `.verify/evidence/<AAAAMMDD-HHMMSS>-<feature>/` (git-ignored, survives cleanup). Use absolute paths in `take_screenshot filePath`.
- Capture the **action and the result**: a screenshot before submitting, one of the resulting screen, the relevant `list_network_requests` lines (method, path, status) saved as `red.txt`, and the DB rows proving the side effect saved as `db-*.txt`.
- Proof standards: go through the real UI path (no test-only endpoints, no setting values via JS); for every write, show the row in SQLite, not just the toast; include one negative case when the feature has an obvious one (wrong password, no open cash register, insufficient stock).
- The only mock is the vendor signing key (launch.py swaps `licencia_firma.RUTA_PUBLICA_DEFECTO` for a throwaway one, the same way `tests/test_setup_alta.py` does). Everything else is production code. Licence/signup **signature validation against the real public key** is therefore NOT proven by this skill; `tests/test_zz_licencia.py` and `tools_licencia/test_firma_e2e.py` cover it.

## Cleanup

```bash
app/.venv/Scripts/python.exe .claude/skills/verify-pos/scripts/cleanup.py
```

Then `close_page` the pages you opened. A 500 shows a short code (`(código AB12CD)`); its trace is in `.verify/run/data/pos-backend.log` while the run is alive (copy it to the evidence folder before cleanup if you need it). Run cleanup after **every** run, including failed ones. The background launch command then exits with code 1 (taskkill): expected. Confirm `.verify/evidence/<run>/` still lists your files.

## Feature map

`features/README.md` indexes one file per user-facing feature. Keep it honest with `/maintain-verification-skill` when screens, ids or endpoints change.
