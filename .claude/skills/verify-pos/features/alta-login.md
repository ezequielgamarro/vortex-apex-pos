# Signup (alta inicial) and login

First-run wizard that creates the admin with a vendor-signed code, then email/password login. Proven end to end on 2026-12-08.

## Sub-features

- Signup wizard: shows this PC's huella, takes the signed code + admin name, email, password (min 8) and confirmation. Success logs the admin in.
- Login with email/password; wrong password shows an error and stays on the page.
- Logout from the sidebar (`Cerrar sesión`).
- Password recovery with a signed code (`recuperar.html`, `POST /api/setup/recuperar`): not mapped yet.

## How to get to it (user POV)

Open the app. With no users, `/` → `login.html` → `setup.html` ("Configuración inicial"). After signup the admin lands on `reportes.html`. Later sessions start at `login.html` ("Iniciar sesión").

## Driving it with chrome-devtools MCP

1. Instance launched + `doctor.py` OK; `GET /api/setup/estado` says `"necesita_setup":true`.
2. `alta_code.py` → copy the printed `VXA....` code.
3. `new_page` `http://127.0.0.1:8000/` isolatedContext `verify-pos` → snapshot shows heading "Configuración inicial" and textbox "Huella de esta PC ..." with the same huella as `/api/setup/estado`.
4. Fill textboxes "Código de alta" (`#setup-codigo`), "Nombre del administrador" (`#setup-nombre`), "Correo electrónico" (`#setup-email`), "Contraseña" (`#setup-password`), "Repetir contraseña" (`#setup-password2`). Screenshot. Click button "Crear administrador".
5. `wait_for` the admin name (e.g. "Verificador Apex") → page "Reportes | Punto de Venta", profile button "<initial> <name> Admin".
6. Click link "Cerrar sesión" → `login.html`.
7. Negative: fill "Correo electrónico" (`#login-email`) and a wrong "Contraseña" (`#login-password`), click "Iniciar sesión". `evaluate_script` reading `#login-error` innerText → "Credenciales incorrectas"; URL still `/login.html`; network `POST /api/auth/login [401]`.
8. Fill the right password, click "Iniciar sesión", `wait_for` the admin name → `reportes.html`; network `POST /api/auth/login [200]`, `GET /api/auth/perfil [200]`.

Proof: screens of steps 4, 5, 7, 8; network lines; and `select id,email,rol,activo,rubro from usuarios` → exactly one row `(1, '<email>', 'admin', 1, 'general')` (email is stored lower-cased).

## Gotchas

- The code is bound to the huella AND to the throwaway key of the current launch: relaunching wipes the instance, so generate a new code each run.
- A second signup attempt returns 409 "Esta instalación ya fue configurada."; `alta_code.py` refuses earlier.
- After signup there is no separate login: `POST /api/setup/inicializar` returns the token and the UI is already authenticated.
- `#login-error` exists hidden in the DOM; check it is visible (no `hidden` class) before reading it.
