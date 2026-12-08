# verify-pos feature map

One file per user-facing feature. Each has `Sub-features`, `How to get to it (user POV)`, `Driving it with chrome-devtools MCP`, `Gotchas`.

| Feature | File | Status |
|---|---|---|
| Signup (alta inicial) + login/logout | [alta-login.md](alta-login.md) | **Proven** 2026-12-08 (evidence `.verify/evidence/20261208-alta-login/`) |
| Cash register open/close | [caja.md](caja.md) | **Proven** 2026-12-08 (evidence `.verify/evidence/20261208-caja/`) |
| Inventory: products and categories | [inventario.md](inventario.md) | **Proven** 2026-12-08 (evidence `.verify/evidence/20261208-inventario/`) |
| POS cash sale with "paga con" and change | [venta-pos.md](venta-pos.md) | **Proven** 2026-12-08 (evidence `.verify/evidence/20261208-venta-pos/`) |
| Licence: demo, block screen, activation | [licencia.md](licencia.md) | **Proven** 2026-12-08 (evidence `.verify/evidence/20261208-licencia/`) |

Journey order on a fresh instance: alta-login → inventario (create a product with stock) → caja (open) → venta-pos → caja (close). Licencia is independent.

"Drafted" files list selectors and endpoints read from the code; the first run that drives one must fix whatever is wrong and flip its status here. A failing journey is reported with the reason in that file's Gotchas, never weakened to pass.

Not mapped yet: ventas (sales history), historial-cajas, cuentas corrientes, usuarios, configuración del negocio, reportes, recuperar contraseña, lector de códigos de barras.
