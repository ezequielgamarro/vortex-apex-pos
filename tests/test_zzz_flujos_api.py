"""Pruebas de CARACTERIZACIÓN de los flujos principales de la API.

Red de seguridad antes de refactorizar los routers a servicios: fijan el
comportamiento ACTUAL (códigos de estado y campos clave) de cada router. Si un
comportamiento parece un bug, igual se fija tal cual está y se anota en un
comentario `# OJO:`.

Se llama `test_zzz_*` para correr ÚLTIMO: comparte la base temporal con el resto
de la suite. Crea su propio administrador y cajero directo en la base (emails
únicos) y deja la licencia en un estado que permite escribir (test_zz_licencia
puede haberla dejado vencida).
"""

import os
import tempfile
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal

os.environ.setdefault("USER_DATA_DIR", tempfile.mkdtemp(prefix="pos_test_"))
for _var in ("SECRET_KEY", "ADMIN_PASSWORD", "ADMIN_EMAIL", "ENV", "CORS_ORIGINS"):
    os.environ.pop(_var, None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.dependencies import hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Licencia, Usuario, now_utc  # noqa: E402
from app.services import hora_externa, licencia_service  # noqa: E402

_SUFIJO = uuid.uuid4().hex[:8]
ADMIN_EMAIL = f"admin-flujos-{_SUFIJO}@comercio.test"
ADMIN_PASS = "clave-admin-flujos-123"
CAJERO_EMAIL = f"cajero-flujos-{_SUFIJO}@comercio.test"
CAJERO_PASS = "clave-cajero-flujos-123"


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------
@pytest.fixture(autouse=True)
def sin_internet(monkeypatch):
    """La hora externa siempre falla: las pruebas no dependen de la red."""
    monkeypatch.setattr(hora_externa, "_consultar_hora_externa", lambda: None)
    hora_externa._cache.update({"fecha": None, "obtenida_en": None, "fallo_en": None})


@pytest.fixture(scope="module")
def client():
    with TestClient(app) as c:
        yield c


@pytest.fixture(scope="module", autouse=True)
def licencia_vigente(client):
    """Deja la licencia vigente y sin código firmado, para poder escribir."""
    db = SessionLocal()
    try:
        lic = db.query(Licencia).first()
        if lic is None:
            lic = Licencia(cliente_id="demo")
            db.add(lic)
        lic.estado = "activa"
        lic.fecha_vencimiento = datetime(2099, 1, 1)
        lic.dias_gracia = 3
        lic.codigo_activacion = None
        lic.tipo_activacion = None
        lic.ultimo_ping = now_utc()
        db.commit()
    finally:
        db.close()
    licencia_service._cache_vigencia.clear()
    yield
    licencia_service._cache_vigencia.clear()


@pytest.fixture(scope="module")
def usuarios(client, licencia_vigente):
    """Crea admin y cajero propios directo en la base; devuelve sus ids."""
    db = SessionLocal()
    try:
        admin = Usuario(
            email=ADMIN_EMAIL,
            nombre_completo="Admin Flujos",
            password_hash=hash_password(ADMIN_PASS),
            rol="admin",
            rubro="general",
            activo=True,
        )
        cajero = Usuario(
            email=CAJERO_EMAIL,
            nombre_completo="Cajero Flujos",
            password_hash=hash_password(CAJERO_PASS),
            rol="cajero",
            rubro="general",
            activo=True,
        )
        db.add_all([admin, cajero])
        db.commit()
        return {"admin": admin.id, "cajero": cajero.id}
    finally:
        db.close()


def _login(client, email, password) -> dict:
    r = client.post("/api/auth/login", data={"username": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def admin(client, usuarios):
    return _login(client, ADMIN_EMAIL, ADMIN_PASS)


@pytest.fixture(scope="module")
def cajero(client, usuarios):
    return _login(client, CAJERO_EMAIL, CAJERO_PASS)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _crear_producto(client, admin, precio="100", stock="10", **extra) -> dict:
    """Crea un producto con nombre y código únicos y devuelve su JSON."""
    uid = uuid.uuid4().hex[:8]
    body = {
        "nombre": f"Prod {uid}",
        "codigo_barras": f"COD-{uid}",
        "precio": precio,
        "costo": "40",
        "stock": stock,
        "stock_minimo": "2",
        **extra,
    }
    r = client.post("/api/productos", headers=admin, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def _asegurar_caja(client, headers, monto="1000") -> dict:
    """Abre la caja del usuario si no tiene una abierta; devuelve la activa."""
    r = client.get("/api/arqueo/activo", headers=headers)
    assert r.status_code == 200
    if r.json() is None:
        r = client.post(
            "/api/arqueo/abrir", headers=headers, json={"monto_inicial": monto}
        )
        assert r.status_code == 201, r.text
    return client.get("/api/arqueo/activo", headers=headers).json()


def _cerrar_caja(client, headers, monto_final="0"):
    return client.post(
        "/api/arqueo/cerrar", headers=headers, json={"monto_final": monto_final}
    )


def _vender(client, headers, items, metodo="efectivo", **extra):
    return client.post(
        "/api/ventas", headers=headers, json={"items": items, "metodo_pago": metodo, **extra}
    )


def _stock(client, admin, producto_id) -> Decimal:
    r = client.get(f"/api/productos/{producto_id}", headers=admin)
    assert r.status_code == 200, r.text
    return Decimal(str(r.json()["stock"]))


# ---------------------------------------------------------------------------
# categorias.py
# ---------------------------------------------------------------------------
def test_categorias_crear_idempotente_y_listar(client, admin):
    nombre = f"Cat {uuid.uuid4().hex[:8]}"
    r = client.post("/api/categorias", headers=admin, json={"nombre": nombre})
    assert r.status_code == 201, r.text
    creada = r.json()
    assert creada["nombre"] == nombre and isinstance(creada["id"], int)

    # Idempotente por nombre (sin distinguir mayúsculas): devuelve la misma.
    r2 = client.post("/api/categorias", headers=admin, json={"nombre": nombre.upper()})
    assert r2.status_code in (200, 201), r2.text
    assert r2.json()["id"] == creada["id"]

    r3 = client.get("/api/categorias", headers=admin)
    assert r3.status_code == 200
    assert [c["id"] for c in r3.json()].count(creada["id"]) == 1


def test_categorias_cajero_no_puede_crear_403(client, cajero):
    r = client.post("/api/categorias", headers=cajero, json={"nombre": "x"})
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# productos.py
# ---------------------------------------------------------------------------
def test_productos_crear_listar_buscar_editar_ajustar_y_borrar(client, admin):
    p = _crear_producto(client, admin, precio="150.50", stock="10", categoria="CatX")
    pid = p["id"]
    assert Decimal(str(p["precio"])) == Decimal("150.50")
    assert Decimal(str(p["stock"])) == 10
    assert p["activo"] is True

    # Listar con filtro por categoría exacta.
    r = client.get("/api/productos", headers=admin, params={"categoria": "CatX"})
    assert r.status_code == 200
    assert pid in [x["id"] for x in r.json()]

    # Buscar por código de barras.
    r = client.get(f"/api/productos/codigo/{p['codigo_barras']}", headers=admin)
    assert r.status_code == 200 and r.json()["id"] == pid

    # Editar (PATCH parcial).
    r = client.patch(
        f"/api/productos/{pid}", headers=admin, json={"nombre": "Renombrado", "precio": "200"}
    )
    assert r.status_code == 200, r.text
    assert r.json()["nombre"] == "Renombrado"
    assert Decimal(str(r.json()["precio"])) == 200

    # Ajuste de stock: +5 y luego -3 (cantidad por query string).
    r = client.patch(f"/api/productos/{pid}/stock", headers=admin, params={"cantidad": "5"})
    assert r.status_code == 200 and Decimal(str(r.json()["stock"])) == 15
    r = client.patch(f"/api/productos/{pid}/stock", headers=admin, params={"cantidad": "-3"})
    assert r.status_code == 200 and Decimal(str(r.json()["stock"])) == 12

    # Borrado definitivo (204) y luego 404.
    assert client.delete(f"/api/productos/{pid}", headers=admin).status_code == 204
    assert client.get(f"/api/productos/{pid}", headers=admin).status_code == 404


def test_productos_patch_con_null_vacia_campos_opcionales(client, admin):
    p = _crear_producto(client, admin, categoria="Bebidas", marca="Acme")
    r = client.patch(
        f"/api/productos/{p['id']}",
        headers=admin,
        json={"categoria": None, "marca": None, "nombre": None},
    )
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["categoria"] is None and j["marca"] is None
    # En los obligatorios el null se ignora y el resto queda como estaba.
    assert j["nombre"] == p["nombre"] and Decimal(str(j["precio"])) == 100
    # Un PATCH parcial no toca lo que no se mandó.
    r = client.patch(f"/api/productos/{p['id']}", headers=admin, json={"talle": "M"})
    assert r.status_code == 200 and r.json()["talle"] == "M"
    assert r.json()["codigo_barras"] == p["codigo_barras"]


def test_productos_ajuste_deja_stock_negativo_400_y_codigo_inexistente_404(client, admin):
    p = _crear_producto(client, admin, stock="2")
    r = client.patch(f"/api/productos/{p['id']}/stock", headers=admin, params={"cantidad": "-5"})
    assert r.status_code == 400
    assert "stock negativo" in r.json()["detail"].lower()
    assert _stock(client, admin, p["id"]) == 2  # no cambió

    r = client.get("/api/productos/codigo/NO-EXISTE-XYZ", headers=admin)
    assert r.status_code == 404


def test_productos_cajero_no_ve_costos_ni_puede_crear(client, admin, cajero):
    p = _crear_producto(client, admin)
    r = client.get(f"/api/productos/{p['id']}", headers=cajero)
    assert r.status_code == 200
    # OJO: el cajero no recibe el costo (ver _sin_costos en productos.py).
    assert r.json().get("costo") in (None, 0, "0")
    r = client.post(
        "/api/productos", headers=cajero, json={"nombre": "n", "precio": "10"}
    )
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# configuracion.py
# ---------------------------------------------------------------------------
def test_configuracion_get_y_put_admin_y_403_cajero(client, admin, cajero):
    assert client.get("/api/configuracion", headers=cajero).status_code == 200

    nombre = f"Negocio {uuid.uuid4().hex[:6]}"
    r = client.put("/api/configuracion", headers=admin, json={"nombre": f"  {nombre}  "})
    assert r.status_code == 200, r.text
    assert r.json()["nombre"] == nombre  # se recorta
    assert client.get("/api/configuracion", headers=admin).json()["nombre"] == nombre

    # Nombre vacío: validación de Pydantic (422).
    assert client.put("/api/configuracion", headers=admin, json={"nombre": "  "}).status_code == 422
    # Un cajero no puede cambiarla.
    assert client.put("/api/configuracion", headers=cajero, json={"nombre": "x"}).status_code == 403


# ---------------------------------------------------------------------------
# arqueo.py
# ---------------------------------------------------------------------------
def test_arqueo_abrir_movimiento_estado_cerrar_e_historial(client, cajero):
    # Estado inicial: si quedó una caja abierta de otro test, se cierra.
    if client.get("/api/arqueo/activo", headers=cajero).json() is not None:
        assert _cerrar_caja(client, cajero).status_code == 200
    assert client.get("/api/arqueo/activo", headers=cajero).json() is None

    r = client.post(
        "/api/arqueo/abrir",
        headers=cajero,
        json={"monto_inicial": "500", "observaciones": "turno test"},
    )
    assert r.status_code == 201, r.text
    caja = r.json()
    assert caja["estado"] == "abierto" and Decimal(str(caja["monto_inicial"])) == 500

    # Abrir otra vez con una abierta: 409.
    r = client.post("/api/arqueo/abrir", headers=cajero, json={"monto_inicial": "1"})
    assert r.status_code == 409

    # Movimientos manuales en efectivo: +200 / -50.
    r = client.post(
        "/api/arqueo/movimiento",
        headers=cajero,
        json={"tipo": "ingreso", "monto": "200", "concepto": "cambio"},
    )
    assert r.status_code == 201 and r.json()["tipo"] == "ingreso"
    r = client.post(
        "/api/arqueo/movimiento",
        headers=cajero,
        json={"tipo": "egreso", "monto": "50", "concepto": "gasto"},
    )
    assert r.status_code == 201

    # Estado / resumen de la caja activa.
    act = client.get("/api/arqueo/activo", headers=cajero).json()
    assert act["id"] == caja["id"]
    res = client.get("/api/arqueo/resumen", headers=cajero)
    assert res.status_code == 200
    d = res.json()
    assert Decimal(str(d["ingresos_manuales"])) == 200
    assert Decimal(str(d["egresos_manuales"])) == 50
    assert Decimal(str(d["total_esperado"])) == 650
    assert len(d["movimientos"]) == 2

    # Cierre: contó 640 -> diferencia -10.
    r = _cerrar_caja(client, cajero, "640")
    assert r.status_code == 200, r.text
    c = r.json()
    assert c["arqueo_id"] == caja["id"]
    assert Decimal(str(c["total_esperado"])) == 650
    assert Decimal(str(c["monto_final"])) == 640
    assert Decimal(str(c["diferencia"])) == -10

    # Historial: aparece cerrado con su diferencia.
    h = client.get("/api/arqueo/historial", headers=cajero)
    assert h.status_code == 200
    ids = {x["id"]: x for x in h.json()}
    assert caja["id"] in ids and ids[caja["id"]]["estado"] == "cerrado"
    assert Decimal(str(ids[caja["id"]]["diferencia"])) == -10


def test_arqueo_movimiento_y_cierre_sin_caja_abierta_409(client, cajero):
    if client.get("/api/arqueo/activo", headers=cajero).json() is not None:
        _cerrar_caja(client, cajero)
    r = client.post(
        "/api/arqueo/movimiento",
        headers=cajero,
        json={"tipo": "ingreso", "monto": "1", "concepto": "x"},
    )
    assert r.status_code == 409
    assert _cerrar_caja(client, cajero).status_code == 409


# ---------------------------------------------------------------------------
# ventas.py
# ---------------------------------------------------------------------------
def test_venta_sin_caja_abierta_devuelve_error(client, admin, cajero):
    p = _crear_producto(client, admin, stock="5")
    if client.get("/api/arqueo/activo", headers=cajero).json() is not None:
        _cerrar_caja(client, cajero)
    r = _vender(client, cajero, [{"producto_id": p["id"], "cantidad": 1}])
    assert r.status_code == 400, r.text
    assert "caja abierta" in r.json()["detail"]
    assert _stock(client, admin, p["id"]) == 5  # no se descontó


def test_venta_baja_stock_y_anular_lo_devuelve(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)

    r = _vender(
        client, admin, [{"producto_id": p["id"], "cantidad": 3}], paga_con="500", vuelto="200"
    )
    assert r.status_code == 201, r.text
    v = r.json()
    assert Decimal(str(v["total"])) == 300
    assert v["metodo_pago"] == "efectivo" and v["estado"] == "activa"
    assert v["folio"].startswith("V-")
    assert _stock(client, admin, p["id"]) == 7

    # Detalle con ítems.
    d = client.get(f"/api/ventas/{v['id']}/detalle", headers=admin)
    assert d.status_code == 200
    assert Decimal(str(d.json()["items"][0]["cantidad"])) == 3

    # Historial con filtros de fecha = hoy.
    hoy = date.today().isoformat()
    h = client.get(
        "/api/ventas", headers=admin, params={"fecha_desde": hoy, "fecha_hasta": hoy}
    )
    assert h.status_code == 200
    assert v["id"] in [x["id"] for x in h.json()]
    # Un día futuro no la incluye.
    manana = (date.today() + timedelta(days=2)).isoformat()
    h2 = client.get("/api/ventas", headers=admin, params={"fecha_desde": manana})
    assert v["id"] not in [x["id"] for x in h2.json()]

    # Historial detallado trae nombre de producto y subtotal.
    hd = client.get("/api/ventas/historial-detallado", headers=admin)
    assert hd.status_code == 200
    mia = next(x for x in hd.json() if x["id"] == v["id"])
    assert mia["items"][0]["nombre_producto"] == p["nombre"]
    assert Decimal(str(mia["items"][0]["subtotal"])) == 300

    # Anular: contraseña incorrecta -> 401, correcta -> stock vuelve.
    mal = client.post(
        f"/api/ventas/{v['id']}/anular", headers=admin, json={"motivo": "x", "password": "mala"}
    )
    assert mal.status_code == 401
    assert _stock(client, admin, p["id"]) == 7

    ok = client.post(
        f"/api/ventas/{v['id']}/anular",
        headers=admin,
        json={"motivo": "error de carga", "password": ADMIN_PASS},
    )
    assert ok.status_code == 200, ok.text
    a = ok.json()
    assert a["estado"] == "anulada" and Decimal(str(a["total_revertido"])) == 300
    # stock_devuelto son UNIDADES devueltas (antes contaba ítems: daba 1).
    assert Decimal(str(a["stock_devuelto"])) == 3
    assert _stock(client, admin, p["id"]) == 10

    # Ya anulada: 409. Venta inexistente: 404.
    again = client.post(
        f"/api/ventas/{v['id']}/anular",
        headers=admin,
        json={"motivo": "x", "password": ADMIN_PASS},
    )
    assert again.status_code == 409
    nada = client.post(
        f"/api/ventas/{uuid.uuid4()}/anular",
        headers=admin,
        json={"motivo": "x", "password": ADMIN_PASS},
    )
    assert nada.status_code == 404


def _vender_y_anular(client, admin, producto_id, cantidad) -> dict:
    r = _vender(client, admin, [{"producto_id": producto_id, "cantidad": cantidad}])
    assert r.status_code == 201, r.text
    ok = client.post(
        f"/api/ventas/{r.json()['id']}/anular",
        headers=admin,
        json={"motivo": "prueba", "password": ADMIN_PASS},
    )
    assert ok.status_code == 200, ok.text
    return ok.json()


def test_anular_servicio_ilimitado_no_le_pone_tope(client, admin):
    """Un servicio con stock 0 es ilimitado: ni la venta ni la anulación lo tocan."""
    s = _crear_producto(client, admin, stock="0", tipo_unidad="servicio")
    _asegurar_caja(client, admin)
    a = _vender_y_anular(client, admin, s["id"], 4)
    assert Decimal(str(a["stock_devuelto"])) == 0
    assert _stock(client, admin, s["id"]) == 0


def test_anular_servicio_con_tope_devuelve_stock(client, admin):
    """Con stock > 0 el servicio funciona como tope: se descuenta y se devuelve."""
    s = _crear_producto(client, admin, stock="5", tipo_unidad="servicio")
    _asegurar_caja(client, admin)
    a = _vender_y_anular(client, admin, s["id"], 2)
    assert Decimal(str(a["stock_devuelto"])) == 2
    assert _stock(client, admin, s["id"]) == 5


def test_anular_venta_vieja_sin_flag_usa_la_regla_del_tipo(client, admin):
    """Ventas anteriores a la 1.5.0 tienen descuenta_stock NULL."""
    from app.models import VentaItem  # noqa: PLC0415

    s = _crear_producto(client, admin, stock="0", tipo_unidad="servicio")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [{"producto_id": s["id"], "cantidad": 3}])
    assert r.status_code == 201, r.text
    db = SessionLocal()
    try:
        item = db.query(VentaItem).filter(VentaItem.producto_id == uuid.UUID(s["id"])).one()
        assert item.descuenta_stock is False
        item.descuenta_stock = None
        db.commit()
    finally:
        db.close()
    ok = client.post(
        f"/api/ventas/{r.json()['id']}/anular",
        headers=admin,
        json={"motivo": "prueba", "password": ADMIN_PASS},
    )
    assert ok.status_code == 200, ok.text
    assert _stock(client, admin, s["id"]) == 0


def test_producto_vendido_no_se_puede_borrar_409(client, admin):
    """Un producto con ventas se desactiva, no se borra (antes daba 500)."""
    p = _crear_producto(client, admin, precio="50", stock="5")
    _asegurar_caja(client, admin)
    v = _vender(client, admin, [{"producto_id": p["id"], "cantidad": 1}])
    assert v.status_code == 201, v.text

    borrar = client.delete(f"/api/productos/{p['id']}", headers=admin)
    assert borrar.status_code == 409, borrar.text
    assert "Desactivalo" in borrar.json()["detail"]
    assert client.get(f"/api/productos/{p['id']}", headers=admin).status_code == 200

    hd = client.get("/api/ventas/historial-detallado", headers=admin)
    assert hd.status_code == 200, hd.text
    mia = next(x for x in hd.json() if x["id"] == v.json()["id"])
    assert mia["items"][0]["nombre_producto"] == p["nombre"]


def test_venta_stock_insuficiente_y_cajero_no_anula(client, admin, cajero):
    p = _crear_producto(client, admin, stock="2")
    _asegurar_caja(client, cajero)
    r = _vender(client, cajero, [{"producto_id": p["id"], "cantidad": 5}])
    assert r.status_code == 400, r.text
    assert _stock(client, admin, p["id"]) == 2

    ok = _vender(client, cajero, [{"producto_id": p["id"], "cantidad": 1}])
    assert ok.status_code == 201
    # Un cajero ve solo lo suyo y no puede anular (403).
    r = client.post(
        f"/api/ventas/{ok.json()['id']}/anular",
        headers=cajero,
        json={"motivo": "x", "password": CAJERO_PASS},
    )
    assert r.status_code == 403


# ---------------------------------------------------------------------------
# cuentas.py
# ---------------------------------------------------------------------------
def test_cuenta_corriente_alta_fiado_abono_y_saldo(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)

    r = client.post(
        "/api/clientes", headers=admin, json={"nombre": f"Cli {uuid.uuid4().hex[:6]}", "telefono": "123"}
    )
    assert r.status_code == 201, r.text
    cli = r.json()
    assert Decimal(str(cli["saldo_deuda"])) == 0

    # Fiado: el total (2 x 100) pasa a deuda y baja stock.
    v = _vender(
        client,
        admin,
        [{"producto_id": p["id"], "cantidad": 2}],
        metodo="cuenta_corriente",
        cliente_id=cli["id"],
    )
    assert v.status_code == 201, v.text
    assert Decimal(str(v.json()["total"])) == 200
    assert _stock(client, admin, p["id"]) == 8
    det = client.get(f"/api/clientes/{cli['id']}", headers=admin).json()
    assert Decimal(str(det["saldo_deuda"])) == 200
    assert [m["tipo"] for m in det["movimientos"]] == ["cargo"]

    # Abono parcial de 80 -> saldo 120.
    r = client.post(
        f"/api/clientes/{cli['id']}/abonos", headers=admin, json={"monto": "80", "concepto": "pago"}
    )
    assert r.status_code == 201, r.text
    assert Decimal(str(r.json()["saldo_deuda"])) == 120

    # Abono mayor a la deuda: el sobrante queda a favor (saldo negativo).
    r = client.post(f"/api/clientes/{cli['id']}/abonos", headers=admin, json={"monto": "500"})
    assert r.status_code == 201
    assert Decimal(str(r.json()["saldo_deuda"])) == -380

    movs = client.get("/api/movimientos", headers=admin, params={"cliente_id": cli["id"]})
    assert movs.status_code == 200
    assert sorted(m["tipo"] for m in movs.json()) == ["abono", "abono", "cargo"]

    # Con saldo a favor el cliente ya no figura entre los deudores.
    deudores = client.get("/api/clientes", headers=admin, params={"solo_deudores": "true"})
    assert cli["id"] not in [c["id"] for c in deudores.json()]


def test_cuenta_corriente_errores_404_y_fiado_sin_cliente_422(client, admin):
    _asegurar_caja(client, admin)
    assert client.get("/api/clientes/99999999", headers=admin).status_code == 404
    r = client.post("/api/clientes/99999999/abonos", headers=admin, json={"monto": "10"})
    assert r.status_code == 404
    p = _crear_producto(client, admin)
    r = _vender(client, admin, [{"producto_id": p["id"], "cantidad": 1}], metodo="cuenta_corriente")
    assert r.status_code == 422  # el schema exige cliente_id


# ---------------------------------------------------------------------------
# reportes.py
# ---------------------------------------------------------------------------
def test_reportes_reflejan_la_venta_en_totales_y_dashboard(client, admin):
    p = _crear_producto(client, admin, precio="250", stock="20")
    _asegurar_caja(client, admin)
    hoy = date.today().isoformat()

    antes = client.get(
        "/api/reportes/ventas", headers=admin, params={"fecha_desde": hoy, "fecha_hasta": hoy}
    ).json()
    dash_antes = client.get(
        "/api/reportes/dashboard", headers=admin, params={"agrupacion": "dias", "rango": 7}
    ).json()

    v = _vender(client, admin, [{"producto_id": p["id"], "cantidad": 4}], metodo="tarjeta")
    assert v.status_code == 201, v.text  # total 1000

    r = client.get(
        "/api/reportes/ventas", headers=admin, params={"fecha_desde": hoy, "fecha_hasta": hoy}
    )
    assert r.status_code == 200
    d = r.json()
    assert d["cantidad_ventas"] == antes["cantidad_ventas"] + 1
    assert Decimal(str(d["total_vendido"])) - Decimal(str(antes["total_vendido"])) == 1000
    assert (
        Decimal(str(d["por_metodo_pago"]["tarjeta"]))
        - Decimal(str(antes["por_metodo_pago"].get("tarjeta", 0)))
        == 1000
    )

    mv = client.get(
        "/api/reportes/mas-vendidos", headers=admin, params={"fecha_desde": hoy, "fecha_hasta": hoy}
    )
    assert mv.status_code == 200
    fila = next(x for x in mv.json() if x["producto_id"] == p["id"].replace("-", "") or x["producto_id"] == p["id"])
    assert Decimal(str(fila["cantidad_total"])) == 4
    assert Decimal(str(fila["importe_total"])) == 1000

    # Dashboard por días.
    dd = client.get(
        "/api/reportes/dashboard", headers=admin, params={"agrupacion": "dias", "rango": 7}
    )
    assert dd.status_code == 200
    j = dd.json()
    assert j["agrupacion"] == "dias" and j["rango"] == 7
    assert len(j["serie_ventas"]) == 7
    assert j["serie_ventas"][-1]["periodo"] == hoy
    hoy_antes = next(x for x in dash_antes["serie_ventas"] if x["periodo"] == hoy)
    assert Decimal(str(j["serie_ventas"][-1]["total"])) - Decimal(str(hoy_antes["total"])) == 1000
    assert j["serie_ventas"][-1]["cantidad"] == hoy_antes["cantidad"] + 1
    assert any(m["metodo_pago"] == "tarjeta" for m in j["por_metodo_pago"])

    # Dashboard por meses.
    dm = client.get(
        "/api/reportes/dashboard", headers=admin, params={"agrupacion": "meses", "rango": 3}
    )
    assert dm.status_code == 200
    jm = dm.json()
    assert jm["agrupacion"] == "meses" and len(jm["serie_ventas"]) == 3
    assert jm["serie_ventas"][-1]["periodo"] == date.today().strftime("%Y-%m")
    assert Decimal(str(jm["serie_ventas"][-1]["total"])) >= 1000


def test_reportes_cajero_403_y_agrupacion_invalida_422(client, admin, cajero):
    hoy = date.today().isoformat()
    r = client.get(
        "/api/reportes/ventas", headers=cajero, params={"fecha_desde": hoy, "fecha_hasta": hoy}
    )
    assert r.status_code == 403
    r = client.get("/api/reportes/dashboard", headers=admin, params={"agrupacion": "anios"})
    assert r.status_code == 422


# ---------------------------------------------------------------------------
# exportar.py
# ---------------------------------------------------------------------------
def test_exportar_todo_devuelve_xlsx_y_cajero_403(client, admin, cajero):
    r = client.get("/api/exportar-todo", headers=admin)
    assert r.status_code == 200
    assert "spreadsheetml" in r.headers["content-type"]
    assert "respaldo_vortex_apex.xlsx" in r.headers["content-disposition"]
    assert r.content[:2] == b"PK"  # un .xlsx es un zip
    assert client.get("/api/exportar-todo", headers=cajero).status_code == 403


# ---------------------------------------------------------------------------
# auth.py
# ---------------------------------------------------------------------------
def test_auth_login_perfil_listar_crear_cajero_y_cambiar_rol(client, admin):
    # Login con credenciales malas: 401.
    r = client.post("/api/auth/login", data={"username": ADMIN_EMAIL, "password": "incorrecta"})
    assert r.status_code == 401

    perfil = client.get("/api/auth/perfil", headers=admin)
    assert perfil.status_code == 200
    pj = perfil.json()
    assert pj["email"] == ADMIN_EMAIL and pj["rol"] == "admin"
    assert pj["es_superadmin"] is False

    usuarios = client.get("/api/auth/usuarios", headers=admin)
    assert usuarios.status_code == 200
    assert ADMIN_EMAIL in [u["email"] for u in usuarios.json()]

    email = f"nuevo-{uuid.uuid4().hex[:8]}@comercio.test"
    r = client.post(
        "/api/auth/usuarios",
        headers=admin,
        json={"nombre": "Nuevo Cajero", "email": email.upper(), "password": "secreto123"},
    )
    assert r.status_code == 201, r.text
    nuevo = r.json()
    assert nuevo["rol"] == "cajero" and nuevo["email"] == email  # email normalizado

    # Email repetido: 409. Contraseña corta: 400.
    assert client.post(
        "/api/auth/usuarios",
        headers=admin,
        json={"nombre": "Dup", "email": email, "password": "secreto123"},
    ).status_code == 409
    assert client.post(
        "/api/auth/usuarios",
        headers=admin,
        json={"nombre": "Corta", "email": "otro@x.test", "password": "123"},
    ).status_code == 400

    # Cambiar rol a admin y rol inválido -> 400, usuario inexistente -> 404.
    r = client.patch(f"/api/auth/usuarios/{nuevo['id']}/rol", headers=admin, params={"rol": "admin"})
    assert r.status_code == 200 and r.json()["rol"] == "admin"
    r = client.patch(f"/api/auth/usuarios/{nuevo['id']}/rol", headers=admin, params={"rol": "dios"})
    assert r.status_code == 400
    r = client.patch("/api/auth/usuarios/99999999/rol", headers=admin, params={"rol": "cajero"})
    assert r.status_code == 404


def test_auth_cajero_recibe_403_en_endpoints_solo_admin_y_sin_token_401(client, cajero):
    assert client.get("/api/auth/usuarios", headers=cajero).status_code == 403
    assert client.get("/api/auth/perfil", headers=cajero).json()["rol"] == "cajero"
    assert client.get("/api/auth/perfil").status_code == 401


# ---------------------------------------------------------------------------
# licencia.py y setup.py
# ---------------------------------------------------------------------------
def test_licencia_estado_con_licencia_vigente(client, admin):
    r = client.get("/api/licencia/estado", headers=admin)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["bloqueada"] is False
    assert j["estado"] in ("activa", "por_vencer")
    assert j["fecha_vencimiento"].startswith("2099-01-01")
    # Sin sesión no se consulta.
    assert client.get("/api/licencia/estado").status_code == 401


def test_setup_estado_no_necesita_setup_si_hay_usuarios(client, usuarios):
    r = client.get("/api/setup/estado")
    assert r.status_code == 200
    assert r.json()["necesita_setup"] is False
