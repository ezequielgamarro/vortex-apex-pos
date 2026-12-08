# Venta POS (cash sale with "paga con" and change)

Page `pos.html` ("Punto de Venta") shows the product catalog and a cart; charging in cash records a sale, subtracts stock and stores the amount tendered and the change.

## Sub-features

- Catalog grid `#pos-catalogo` (one `<button>` card per product, shows name, code, price, stock) and search `#pos-search` (name or barcode; Enter on a scanned code adds the product) -> `GET /api/productos` (and `GET /api/productos/codigo/{codigo}` for barcodes).
- Cart `#carrito-items` with per-line stepper (aria-label "Agregar una unidad de <nombre>" / "Quitar una unidad de <nombre>", remove: "Quitar <nombre>"), counter `#carrito-contador`, `#btn-vaciar-carrito` ("Vaciar"), total `#carrito-total`.
- Payment method `#metodo-pago` (aria-label "Método de pago"; values `efectivo`, `tarjeta`, `transferencia`, `mixto`, `cuenta_corriente`).
- Cash tender: `#paga-con` (aria-label "Paga con", visible only for `efectivo`, inside `#bloque-vuelto`) and live change `#vuelto-monto` (row `#fila-vuelto`).
- Optional free-text customer: "+ Cliente" (`#btn-agregar-cliente`) reveals `#cliente-venta`.
- Charge: `#btn-cobrar` ("Cobrar venta"; shortcut F2) -> `POST /api/ventas` with `{items:[{producto_id,descuento,cantidad}], metodo_pago, cliente, paga_con, vuelto}`.
- Post-sale modal `#modal-venta-completada`: folio in `#vc-folio`, buttons `#btn-vc-nueva` ("Nueva Venta", F4) and `#btn-vc-imprimir` ("Imprimir Comprobante").
- Error banner `#error-caja-sin-abrir` ("Caja no abierta") when no shift is open.
- Weight/service products open `#modal-peso` / `#modal-servicio` instead of adding +1; credit sale (`cuenta_corriente`) needs `#select-cliente-cc`. Not covered here.

## How to get to it (user POV)

1. Log in at `http://127.0.0.1:8000/login.html` (cashier lands directly on `pos.html`; admin lands on `reportes.html` and uses sidebar "Punto de Venta").
2. Preconditions: a shift is open for THIS user (open it in `caja.html`, see `caja.md`) and at least one active product with stock >= 1 exists (see `inventario.md`; product `Producto Verify` / code `VERIFY-001` works).
3. Session: JWT in `localStorage.token` (`auth.js`/`api.js`), plus `localStorage.user` and `localStorage.rol`.

## Driving it with chrome-devtools MCP

1. Pre-check (optional): `navigate_page` `http://127.0.0.1:8000/caja.html`, `take_snapshot`, confirm `#texto-estado` = "Abierta". Record the stock of the test product, e.g. via SQLite: `app/.venv/Scripts/python.exe -c "import sqlite3; c=sqlite3.connect('.verify/run/data/pos_local.db'); print(c.execute(\"select stock from productos where codigo_barras='VERIFY-001'\").fetchall())"`.
2. `navigate_page` to `http://127.0.0.1:8000/pos.html`. `wait_for` text "Venta actual". `take_snapshot`.
3. `fill` `#pos-search` with `Producto Verify` (or its code). `wait_for` the card text "Producto Verify". `click` the card button (the one containing the product name in `#pos-catalogo`). `take_snapshot`: the cart shows the product with quantity 1, `#carrito-contador` = 1, `#carrito-total` equals the price (format es-CL, e.g. `$1.200`).
4. Optionally `click` "Agregar una unidad de Producto Verify" to raise the quantity to 2 and update the total.
5. Confirm `#metodo-pago` = `efectivo` (default). `fill` `#paga-con` with an amount above the total (e.g. total `$2.400` -> `5000`). `wait_for` text on `#vuelto-monto` equal to `$2.600` (paga con minus total). `take_screenshot`.
6. `click` "Cobrar venta" (`#btn-cobrar`). `wait_for` text "Venta completada". Read `#vc-folio` (format `V-YYYYMMDDHHMMSS-xxxx`). `list_network_requests` -> `POST /api/ventas` 201 followed by `GET /api/productos` 200 (catalog refresh); `get_network_request` on the POST to confirm the request body contains `"metodo_pago":"efectivo"`, `"paga_con":5000`, `"vuelto":2600`.
7. `click` "Nueva Venta" (`#btn-vc-nueva`). Cart empties and `#paga-con` is cleared.

Proof: UI shows modal "Venta completada" with a folio, and after "Nueva Venta" the catalog card of the product shows stock reduced by the quantity sold. Side effects:

```
app/.venv/Scripts/python.exe -c "import sqlite3; c=sqlite3.connect('.verify/run/data/pos_local.db'); print(c.execute('select folio,total,metodo_pago,paga_con,vuelto,estado,usuario_id from ventas order by creado_en desc limit 1').fetchall()); print(c.execute('select p.nombre,i.cantidad,i.precio_unitario from venta_items i join productos p on p.id=i.producto_id where i.venta_id=(select id from ventas order by creado_en desc limit 1)').fetchall()); print(c.execute(\"select stock from productos where codigo_barras='VERIFY-001'\").fetchall())"
```

Expect `metodo_pago='efectivo'`, `paga_con=5000`, `vuelto=2600`, `estado='activa'`, item quantity matching the cart, and `stock` reduced by that quantity compared with step 1. Then `navigate_page` to `caja.html`: `#fin-ventas` equals the sale total and `#fin-esperado` = initial + total (confirms the cash sale feeds the shift).

## Gotchas

- Without an open shift `POST /api/ventas` returns 400 "No tienes una caja abierta. Es obligatorio abrir tu caja antes de registrar cobros." and the UI shows `#error-caja-sin-abrir` plus a toast. The check is per user: a shift opened by another user does not count.
- In `efectivo` the UI blocks the charge (toast "El monto ingresado no puede ser menor al total a pagar", no request sent) if `#paga-con` is empty or below the total. `#paga-con` is `type=number`, no thousands separator.
- `vuelto` and `paga_con` are only sent for `efectivo`; for other methods both stay NULL in `ventas`.
- Stock is subtracted at the end of the request; products with stock 0 render as a disabled card with "Agotado" and cannot be clicked. Backend rejects over-selling with 400 "Stock insuficiente...". Services (`tipo_unidad='servicio'`) with stock 0 are unlimited and do not decrement.
- Weight/meter/liter/service products open a modal on click instead of adding 1 unit; for the check use a `unidad` product.
- The cart is NOT cleared after charging; the "Venta completada" modal must be dismissed with "Nueva Venta" or "Imprimir Comprobante" (the latter calls `window.print()`, avoid it in automation).
- Inactive products are rejected by the backend ("no está activo").
- The checkout shortcuts F2/F4 are global (`atajos.js`); prefer clicking the buttons.
- Licence: `POST /api/ventas` returns 402 and redirects to `bloqueo.html` when the licence is expired (see `licencia.md`).
- Search input has no aria-label; use `#pos-search` or placeholder "Buscar por nombre o código de barras...". The product cards have no id/aria-label; match by their visible name text.

## Proven run 2026-12-08

Evidence `.verify/evidence/20261208-venta-pos/`. 2 × "Producto Verify" ($2.400), paga con 5000 → `#vuelto-monto` `$2.600`; `POST /api/ventas` 201 with body `{"items":[{"producto_id":...,"descuento":0,"cantidad":"2.000"}],"metodo_pago":"efectivo","cliente":"Mostrador","paga_con":5000,"vuelto":2600}`; folio `V-20261208104500-D0BADE`; card stock 15 → 13. DB: `('V-...', 2400, 'efectivo', 5000, 2600, 'activa', 1)`, item `('Producto Verify', 2, 1200)`, stock 13. The cash sale fed the shift (`#fin-ventas` $2.400).

- Negative 1 proven: paga con 1000 < total → toast "El monto ingresado no puede ser menor al total a pagar", no request.
- Negative 2 proven: with the shift closed → `POST /api/ventas` 400, banner `#error-caja-sin-abrir` "Caja no abierta" + toast; no sale row, stock unchanged.
- `cantidad` travels as a string `"2.000"`; the backend accepts it. The empty-cart vuelto reads `$0.00` (other money is `$0`).
