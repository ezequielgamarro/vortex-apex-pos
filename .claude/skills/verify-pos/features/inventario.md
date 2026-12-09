# Inventario (products and categories)

Page `inventario.html` lists the catalog and lets an admin create, edit, delete and restock products and create categories; a cashier sees it read-only.

## Sub-features

- Product list with search, filters and sort: `#tabla-productos`, `#buscar-producto`, `#filtro-categoria`, `#filtro-estado`, `#filtro-activo`, `#orden-col`, `#btn-orden-dir` -> `GET /api/productos?categoria=&activo=&estado_stock=&orden=&dir=`.
- Summary cards: `#res-total`, `#res-bajo`, `#res-agotado`, `#res-valor` (admin only; `#res-valor-card`).
- Create product (admin): `#btn-nuevo` ("Nuevo producto") -> `#modal-producto` (form `#form-producto`) -> `POST /api/productos`.
- Edit product (admin): row button "Editar" (`data-editar=<id>`) -> same modal, hidden `#prod-id` set -> `PATCH /api/productos/{id}`.
- Delete product (admin): row button "Eliminar" (`data-eliminar=<id>`) -> `#modal-eliminar` -> `#btn-confirmar-eliminar` -> `DELETE /api/productos/{id}` (hard delete, 204).
- Quick stock +/-: row buttons with aria-label "Agregar una unidad de <nombre>" / "Quitar una unidad de <nombre>" -> `PATCH /api/productos/{id}/stock?cantidad=<delta>`.
- Create category (admin): `#btn-nueva-categoria` (title/aria-label "Crear categoría") -> `#modal-nueva-categoria` (`#categoria-nuevo-nombre`, `#btn-categoria-guardar` "Crear") -> `POST /api/categorias` (idempotent by name, case-insensitive); list via `GET /api/categorias`.
- Excel export/import: `#btn-exportar`, `#btn-importar` (`#input-importar`); not covered here.
- Rubro-dependent fields (brand/size/color, expiry, print variants) show/hide by business rubro; default rubro is `general`.

## How to get to it (user POV)

1. Log in at `http://127.0.0.1:8000/login.html` as an **admin** (cashier cannot create/edit: `#btn-nuevo` is hidden and `#aviso-admin` is shown).
2. Sidebar "Inventario" (href `inventario.html`) or navigate directly to `http://127.0.0.1:8000/inventario.html`.
3. Session: JWT in `localStorage.token`; `localStorage.user` (JSON with `rol`) and `localStorage.rol`. `inventario.js` decides admin via `JSON.parse(localStorage.user).rol === 'admin'`.

## Driving it with chrome-devtools MCP

Precondition: admin session; no licence block (see `licencia.md`).

1. `navigate_page` to `http://127.0.0.1:8000/inventario.html`. `wait_for` text "Inventario" and then `take_snapshot`; confirm "Nuevo producto" (`#btn-nuevo`) is visible.
2. Category first: `click` `#btn-nueva-categoria` (button labelled "Crear categoría"). `wait_for` `#categoria-nuevo-nombre`. `fill` `#categoria-nuevo-nombre` with `VerifyCat`. `click` `#btn-categoria-guardar` ("Crear"). Expect `POST /api/categorias` 201 and the modal closes; `#prod-categoria` (inside the product modal) now has "VerifyCat" selected. (If the product modal is not open yet, open it first with step 3, then do this step from inside it, because the "+" button lives inside `#modal-producto`.)
3. `click` `#btn-nuevo` ("Nuevo producto"). `wait_for` `#modal-producto-titulo` = "Nuevo producto".
4. `fill` `#prod-codigo` `VERIFY-001`, `#prod-nombre` `Producto Verify`, `#prod-costo` `500`, `#prod-precio` `1000`, `#prod-stock` `10`, `#prod-stock-min` `2`. Leave `#prod-tipo` at `unidad`. Select category `VerifyCat` in `#prod-categoria`. (Typing in `#prod-costo` + `#prod-margen` auto-calculates `#prod-precio`; fill `#prod-precio` last so it wins.)
5. `click` "Guardar" (`type=submit` in `#form-producto`). `wait_for` text "Producto Verify". `list_network_requests` -> `POST /api/productos` 201, then `GET /api/productos...` 200.
6. Edit: `click` the "Editar" button in the row of "Producto Verify". `wait_for` `#modal-producto-titulo` != "Nuevo producto". `fill` `#prod-precio` `1200` and `#prod-stock` `15`. `click` "Guardar". Expect `PATCH /api/productos/<id>` 200 and the row to show `$1.200` and stock `15`.
7. `take_screenshot` of the table.

Proof: the table row for "Producto Verify" shows price `$1.200`, stock `15`, category "VerifyCat", badge "Activo"; `#res-total` incremented by 1. Side effect via SQLite:

```
app/.venv/Scripts/python.exe -c "import sqlite3; c=sqlite3.connect('.verify/run/data/pos_local.db'); print(c.execute(\"select id,nombre,codigo_barras,precio,costo,stock,stock_minimo,categoria,tipo_unidad,activo from productos where codigo_barras='VERIFY-001'\").fetchall()); print(c.execute(\"select id,nombre from categorias where nombre='VerifyCat'\").fetchall())"
```

Expect one row each, with `precio=1200`, `stock=15`. Equivalent API check: `evaluate_script` -> `fetch('/api/productos',{headers:{Authorization:'Bearer '+localStorage.token}}).then(r=>r.json())` and find `codigo_barras == 'VERIFY-001'`.

Cleanup (optional): click "Eliminar" on the row, then `click` `#btn-confirmar-eliminar` ("Eliminar") -> `DELETE /api/productos/{id}` 204 and the row disappears; SQLite query returns `[]`. Keep the product instead if the next check is `venta-pos.md`.

## Gotchas

- Creating/editing/deleting products and categories requires the admin role (`requiere_rol("admin")`); a cashier session gets no buttons, and a direct API call gets 403 (which `api.js` turns into a logout + redirect to `login.html`).
- `#prod-precio` must be > 0 (client toast "El precio de venta debe ser mayor a cero." and backend `gt=0`). `#prod-stock` is `required`.
- `codigo_barras` is UNIQUE; a duplicate shows a warning in `#prod-codigo-aviso` and, since 2026-12-08 (`bugfix/casos-de-usuario`), the backend returns 409 "Ya existe un producto con el código de barras «X»." (toast "Error al guardar: ..."). A blank code is stored as NULL, so several products without code coexist. Use a unique code per run.
- `PATCH` ignores fields sent as `null` (`app/routers/productos.py` `editar_producto` filters `v is not None`), so clearing an optional field (e.g. empty description/category) does not persist.
- A cashier's `GET /api/productos` returns `costo` and `porcentaje_ganancia` as null.
- `#res-valor-card` and the +/- stock buttons are admin only.
- Money format is es-CL (`$1.200`); stock values come from the API as Decimal strings.
- The "+" category button has no visible text; locate by `#btn-nueva-categoria` / aria-label "Crear categoría". It is inside the product modal, not on the page toolbar.
- Product modal fields for Marca/Talle/Color, vencimiento and papel/BN only appear for rubros `indumentaria`, `panaderia_alimentos`, `libreria` (`REGLAS_RUBRO` in `inventario.js`). The rubro is read from `localStorage.user.rubro` (saved from `/api/auth/perfil`, column `usuarios.rubro`, default `general`; `rubroActual()` in `inventario.js:85`). Whether `/auth/perfil` actually returns `rubro` was not confirmed.
- Writes to `/api/productos` and `/api/categorias` are blocked with 402 when the licence is expired.

## Proven run 2026-12-08

Evidence `.verify/evidence/20261208-inventario/`. Driven exactly as above: category "VerifyCat" created from the "+" inside the product modal (`POST /api/categorias` 201, auto-selected), product created (`POST /api/productos` 201) and edited to `$1.200` / stock 15 (`PATCH` 200). DB: `('Producto Verify','VERIFY-001',1200,500,0,15,2,'VerifyCat','unidad',1)`.

- Negative proven: price `0` → toast "El precio de venta debe ser mayor a cero.", modal stays open, no request sent.
- Observed: setting `#prod-precio` by hand leaves `porcentaje_ganancia = 0` in the DB (cost 500, price 1200), and the edit modal then shows "Margen % 0,00". Not a test failure; possible data-quality issue for reports. Typo in the edit hint: "Puedés".
- The topbar shows breadcrumbs (`nav[aria-label="Ruta de navegación"]`: "Inicio" / "Inventario"); the page `h1` is "Productos".
