"""Casos de USUARIO REAL contra la API: lo que le puede pasar a un cajero o admin.

Cada prueba fija el comportamiento CORRECTO esperado. Si la app hoy se porta mal,
la prueba queda con `xfail(strict=True)` y el motivo `BUG: ...` (la suite queda
verde y el bug documentado; cuando se arregle, el xfail estricto avisa para
quitar la marca). Si el comportamiento es discutible se fija el actual y se anota
con `# OJO:`.

Se llama `test_zzzzz_*` para correr ÚLTIMO: comparte la base temporal y el
limitador de login con el resto de la suite. Usa sus propios usuarios (emails
únicos, creados directo en la base) y entra una sola vez por usuario.
"""

import io
import os
import tempfile
import uuid
from datetime import date, datetime, timedelta
from decimal import Decimal
from urllib.parse import quote

os.environ.setdefault("USER_DATA_DIR", tempfile.mkdtemp(prefix="pos_test_"))
for _var in ("SECRET_KEY", "ADMIN_PASSWORD", "ADMIN_EMAIL", "ENV", "CORS_ORIGINS"):
    os.environ.pop(_var, None)

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

from app.database import SessionLocal  # noqa: E402
from app.dependencies import crear_token_acceso, hash_password  # noqa: E402
from app.main import app  # noqa: E402
from app.models import Cliente, Licencia, Usuario, now_utc  # noqa: E402
from app.services import hora_externa, licencia_service  # noqa: E402

_SUFIJO = uuid.uuid4().hex[:8]
ADMIN_EMAIL = f"admin-casos-{_SUFIJO}@comercio.test"
ADMIN_PASS = "clave-admin-casos-123"
CAJA_A_EMAIL = f"cajero-a-casos-{_SUFIJO}@comercio.test"
CAJA_B_EMAIL = f"cajero-b-casos-{_SUFIJO}@comercio.test"
CAJERO_PASS = "clave-cajero-casos-123"


def D(valor) -> Decimal:
    return Decimal(str(valor))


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


def _alta_usuario(email, password, rol, nombre="Usuario Casos", activo=True) -> int:
    db = SessionLocal()
    try:
        u = Usuario(
            email=email,
            nombre_completo=nombre,
            password_hash=hash_password(password),
            rol=rol,
            rubro="general",
            activo=activo,
        )
        db.add(u)
        db.commit()
        return u.id
    finally:
        db.close()


@pytest.fixture(scope="module")
def usuarios(client, licencia_vigente):
    return {
        "admin": _alta_usuario(ADMIN_EMAIL, ADMIN_PASS, "admin", "Admin Casos"),
        "cajero_a": _alta_usuario(CAJA_A_EMAIL, CAJERO_PASS, "cajero", "Cajero A"),
        "cajero_b": _alta_usuario(CAJA_B_EMAIL, CAJERO_PASS, "cajero", "Cajero B"),
    }


def _login(client, email, password) -> dict:
    r = client.post("/api/auth/login", data={"username": email, "password": password})
    assert r.status_code == 200, r.text
    return {"Authorization": f"Bearer {r.json()['access_token']}"}


@pytest.fixture(scope="module")
def admin(client, usuarios):
    return _login(client, ADMIN_EMAIL, ADMIN_PASS)


@pytest.fixture(scope="module")
def cajero_a(client, usuarios):
    return _login(client, CAJA_A_EMAIL, CAJERO_PASS)


@pytest.fixture(scope="module")
def cajero_b(client, usuarios):
    return _login(client, CAJA_B_EMAIL, CAJERO_PASS)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _crear_producto(client, admin, precio="100", stock="10", **extra) -> dict:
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
    r = client.get("/api/arqueo/activo", headers=headers)
    assert r.status_code == 200
    if r.json() is None:
        r = client.post("/api/arqueo/abrir", headers=headers, json={"monto_inicial": monto})
        assert r.status_code == 201, r.text
    return client.get("/api/arqueo/activo", headers=headers).json()


def _cerrar_si_abierta(client, headers, monto="0"):
    if client.get("/api/arqueo/activo", headers=headers).json() is not None:
        r = client.post("/api/arqueo/cerrar", headers=headers, json={"monto_final": monto})
        assert r.status_code == 200, r.text


def _caja_nueva(client, headers, monto="1000") -> dict:
    """Cierra la caja del usuario (si hay) y abre una nueva con ese monto inicial."""
    _cerrar_si_abierta(client, headers)
    r = client.post("/api/arqueo/abrir", headers=headers, json={"monto_inicial": monto})
    assert r.status_code == 201, r.text
    return r.json()


def _vender(client, headers, items, metodo="efectivo", **extra):
    return client.post(
        "/api/ventas", headers=headers, json={"items": items, "metodo_pago": metodo, **extra}
    )


def _linea(producto, cantidad=1, **extra) -> dict:
    return {"producto_id": producto["id"], "cantidad": cantidad, **extra}


def _stock(client, admin, producto_id) -> Decimal:
    r = client.get(f"/api/productos/{producto_id}", headers=admin)
    assert r.status_code == 200, r.text
    return D(r.json()["stock"])


def _anular(client, admin, venta_id, password=ADMIN_PASS):
    return client.post(
        f"/api/ventas/{venta_id}/anular",
        headers=admin,
        json={"motivo": "prueba", "password": password},
    )


def _resumen(client, headers) -> dict:
    r = client.get("/api/arqueo/resumen", headers=headers)
    assert r.status_code == 200, r.text
    return r.json()


def _cliente(client, admin, nombre=None) -> dict:
    r = client.post(
        "/api/clientes", headers=admin, json={"nombre": nombre or f"Cli {uuid.uuid4().hex[:6]}"}
    )
    assert r.status_code == 201, r.text
    return r.json()


def _usuario_nuevo(client, rol="cajero", activo=True) -> dict:
    """Crea un usuario directo en la base y entra UNA vez. Devuelve datos y headers."""
    email = f"u-{uuid.uuid4().hex[:10]}@comercio.test"
    pw = "clave-usuario-123"
    uid = _alta_usuario(email, pw, rol, activo=True)
    headers = _login(client, email, pw)
    if not activo:
        db = SessionLocal()
        try:
            db.query(Usuario).filter(Usuario.id == uid).update({"activo": False})
            db.commit()
        finally:
            db.close()
    return {"id": uid, "email": email, "password": pw, "headers": headers}


def _xlsx(filas) -> bytes:
    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    for f in filas:
        ws.append(f)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _importar(client, admin, contenido: bytes, nombre="inv.xlsx"):
    return client.post(
        "/api/productos/importar",
        headers=admin,
        files={"archivo": (nombre, contenido, "application/octet-stream")},
    )


# ===========================================================================
# VENTAS
# ===========================================================================
def test_venta_cantidad_cero_rechazada_422(client, admin):
    p = _crear_producto(client, admin)
    _asegurar_caja(client, admin)
    assert _vender(client, admin, [_linea(p, 0)]).status_code == 422
    assert _stock(client, admin, p["id"]) == 10


def test_venta_cantidad_negativa_rechazada_y_no_infla_stock(client, admin):
    p = _crear_producto(client, admin)
    _asegurar_caja(client, admin)
    assert _vender(client, admin, [_linea(p, -3)]).status_code == 422
    assert _stock(client, admin, p["id"]) == 10


def test_venta_cantidad_decimal_en_producto_unitario_400(client, admin):
    p = _crear_producto(client, admin, tipo_unidad="unidad")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p, "1.5")])
    assert r.status_code == 400, r.text
    assert "entero" in r.json()["detail"]
    assert _stock(client, admin, p["id"]) == 10


def test_venta_producto_por_peso_admite_fraccion_y_descuenta_fraccion(client, admin):
    p = _crear_producto(client, admin, precio="1000", stock="5", tipo_unidad="peso")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p, "0.250")])
    assert r.status_code == 201, r.text
    assert D(r.json()["total"]) == 250
    assert _stock(client, admin, p["id"]) == D("4.75")


def test_venta_por_importe_demasiado_bajo_400(client, admin):
    p = _crear_producto(client, admin, precio="1000", stock="5", tipo_unidad="peso")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [{"producto_id": p["id"], "importe": "0.0001"}])
    assert r.status_code == 400, r.text
    assert _stock(client, admin, p["id"]) == 5


def test_venta_por_importe_en_producto_unitario_400(client, admin):
    p = _crear_producto(client, admin, tipo_unidad="unidad")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [{"producto_id": p["id"], "importe": "50"}])
    assert r.status_code == 400, r.text


def test_venta_carrito_vacio_422(client, admin):
    _asegurar_caja(client, admin)
    assert _vender(client, admin, []).status_code == 422


def test_venta_item_sin_cantidad_ni_importe_422(client, admin):
    p = _crear_producto(client, admin)
    _asegurar_caja(client, admin)
    assert _vender(client, admin, [{"producto_id": p["id"]}]).status_code == 422


def test_venta_producto_inexistente_404(client, admin):
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [{"producto_id": str(uuid.uuid4()), "cantidad": 1}])
    assert r.status_code == 404, r.text


def test_venta_producto_id_malformado_422(client, admin):
    _asegurar_caja(client, admin)
    assert _vender(client, admin, [{"producto_id": "no-es-uuid", "cantidad": 1}]).status_code == 422


def test_venta_mismo_producto_en_dos_lineas_no_pasa_el_stock(client, admin):
    """Dos líneas del mismo producto que juntas superan el stock no deben venderse."""
    p = _crear_producto(client, admin, stock="5")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p, 3), _linea(p, 3)])
    assert r.status_code in (400, 422), r.text
    assert _stock(client, admin, p["id"]) == 5  # no se descontó nada
    # OJO: el schema rechaza repetidos (422) en vez de sumarlos; el cajero tiene que
    # unir las líneas a mano. Es discutible pero seguro: nunca vende de más.


def test_venta_precio_y_total_manipulados_desde_el_cliente_se_ignoran(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p, 3, precio_unitario="1")], total="1", subtotal="1")
    assert r.status_code == 201, r.text
    assert D(r.json()["total"]) == 300  # el backend usa el precio de la base
    d = client.get(f"/api/ventas/{r.json()['id']}/detalle", headers=admin).json()
    assert D(d["items"][0]["precio_unitario"]) == 100


def test_venta_con_descuento_resta_del_total(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p, 2, descuento="50")])
    assert r.status_code == 201, r.text
    assert D(r.json()["total"]) == 150


def test_venta_descuento_mayor_al_bruto_400(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p, 1, descuento="500")])
    assert r.status_code == 400, r.text
    assert _stock(client, admin, p["id"]) == 10


def test_venta_descuento_negativo_422(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    assert _vender(client, admin, [_linea(p, 1, descuento="-50")]).status_code == 422


def test_venta_efectivo_paga_con_menor_al_total_400(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p, 2)], paga_con="150", vuelto="0")
    assert r.status_code == 400, r.text
    assert _stock(client, admin, p["id"]) == 10


def test_venta_efectivo_paga_con_cero_o_negativo_rechazada(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    assert _vender(client, admin, [_linea(p, 1)], paga_con="0").status_code in (400, 422)
    assert _vender(client, admin, [_linea(p, 1)], paga_con="-5").status_code in (400, 422)
    assert _stock(client, admin, p["id"]) == 10


def test_venta_efectivo_paga_con_justo_y_con_vuelto_ok(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    assert _vender(client, admin, [_linea(p, 1)], paga_con="100", vuelto="0").status_code == 201
    r = _vender(client, admin, [_linea(p, 1)], paga_con="150", vuelto="50")
    assert r.status_code == 201, r.text
    assert D(r.json()["vuelto"]) == 50


@pytest.mark.xfail(
    reason="BUG: el vuelto no se valida: acepta vuelto absurdo (500 con paga_con-total=50) y lo imprime en el ticket",
    strict=True,
)
def test_venta_vuelto_incoherente_con_paga_con_se_rechaza(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p, 1)], paga_con="150", vuelto="500")
    assert r.status_code in (400, 422), r.text


def test_venta_tarjeta_ignora_paga_con_menor_al_total(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p, 1)], metodo="tarjeta", paga_con="10")
    # OJO: con tarjeta/transferencia no se valida paga_con (solo aplica a efectivo).
    assert r.status_code == 201, r.text
    assert D(r.json()["total"]) == 100


def test_venta_metodo_de_pago_invalido_422(client, admin):
    p = _crear_producto(client, admin)
    _asegurar_caja(client, admin)
    assert _vender(client, admin, [_linea(p, 1)], metodo="bitcoin").status_code == 422
    assert _vender(client, admin, [_linea(p, 1)], metodo="").status_code == 422
    assert _stock(client, admin, p["id"]) == 10


def test_venta_suma_de_centavos_0_1_mas_0_2_es_exacta(client, admin):
    p1 = _crear_producto(client, admin, precio="0.10", stock="10")
    p2 = _crear_producto(client, admin, precio="0.20", stock="10")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p1, 1), _linea(p2, 1)])
    assert r.status_code == 201, r.text
    assert D(r.json()["total"]) == D("0.30")


def test_venta_total_nunca_tiene_fracciones_de_centavo(client, admin):
    """Un precio con 3 decimales no puede generar un cobro de medio centavo."""
    p = _crear_producto(client, admin, precio="10.005", stock="10")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p, 3)])
    if r.status_code == 201:
        total = D(r.json()["total"])
        assert total == total.quantize(D("0.01")), f"total con fracción de centavo: {total}"
    else:
        assert r.status_code in (400, 422)


@pytest.mark.xfail(
    reason="BUG: venta por importe en producto por peso muestra precio_unitario con muchos decimales (rebote del bruto/cantidad redondeada)",
    strict=True,
)
def test_venta_por_importe_reconstruye_el_total_exacto_en_el_historial(client, admin):
    p = _crear_producto(client, admin, precio="3", stock="10", tipo_unidad="peso")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [{"producto_id": p["id"], "importe": "10"}])
    assert r.status_code == 201, r.text
    assert D(r.json()["total"]) == 10
    d = client.get(f"/api/ventas/{r.json()['id']}/detalle", headers=admin).json()
    it = d["items"][0]
    # El ticket debe poder reconstruirse: cantidad * precio_unitario == total cobrado.
    assert D(it["cantidad"]) * D(it["precio_unitario"]) == 10
    assert D(it["precio_unitario"]) == 3


def test_venta_de_producto_inactivo_400(client, admin):
    p = _crear_producto(client, admin)
    _asegurar_caja(client, admin)
    r = client.patch(f"/api/productos/{p['id']}", headers=admin, json={"activo": False})
    assert r.status_code == 200, r.text
    v = _vender(client, admin, [_linea(p, 1)])
    assert v.status_code == 400, v.text
    assert _stock(client, admin, p["id"]) == 10


def test_venta_sin_token_401(client):
    assert client.post("/api/ventas", json={"items": [], "metodo_pago": "efectivo"}).status_code == 401


def test_venta_agota_stock_y_la_siguiente_falla(client, admin):
    p = _crear_producto(client, admin, stock="3")
    _asegurar_caja(client, admin)
    assert _vender(client, admin, [_linea(p, 3)]).status_code == 201
    assert _stock(client, admin, p["id"]) == 0
    assert _vender(client, admin, [_linea(p, 1)]).status_code == 400


def test_venta_con_un_item_malo_no_descuenta_los_buenos(client, admin):
    p = _crear_producto(client, admin, stock="5")
    q = _crear_producto(client, admin, stock="1")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p, 2), _linea(q, 5)])
    assert r.status_code == 400
    assert _stock(client, admin, p["id"]) == 5
    assert _stock(client, admin, q["id"]) == 1


def test_anular_venta_con_password_vacia_o_faltante_rechazada(client, admin):
    p = _crear_producto(client, admin)
    _asegurar_caja(client, admin)
    v = _vender(client, admin, [_linea(p, 1)]).json()
    r = client.post(f"/api/ventas/{v['id']}/anular", headers=admin, json={"motivo": "x"})
    assert r.status_code == 422
    r = _anular(client, admin, v["id"], password="")
    assert r.status_code == 401
    assert _stock(client, admin, p["id"]) == 9


def test_anular_venta_de_caja_cerrada_409_y_el_arqueo_no_cambia(client, admin, cajero_b):
    p = _crear_producto(client, admin, precio="100", stock="10")
    caja = _caja_nueva(client, cajero_b, "500")
    v = _vender(client, cajero_b, [_linea(p, 2)])
    assert v.status_code == 201, v.text
    cierre = client.post("/api/arqueo/cerrar", headers=cajero_b, json={"monto_final": "700"})
    assert cierre.status_code == 200, cierre.text
    assert D(cierre.json()["total_esperado"]) == 700

    r = _anular(client, admin, v.json()["id"])
    assert r.status_code == 409, r.text
    assert _stock(client, admin, p["id"]) == 8  # el stock no volvió
    res = client.get(f"/api/arqueo/{caja['id']}/resumen", headers=admin).json()
    assert D(res["total_esperado"]) == 700 and D(res["ventas_efectivo"]) == 200


def test_cajero_no_ve_ventas_de_otro_cajero(client, admin, cajero_a, cajero_b):
    p = _crear_producto(client, admin, stock="20")
    _asegurar_caja(client, cajero_a)
    _asegurar_caja(client, cajero_b)
    va = _vender(client, cajero_a, [_linea(p, 1)], cliente="Cli-De-A")
    assert va.status_code == 201, va.text
    vid = va.json()["id"]

    assert client.get(f"/api/ventas/{vid}", headers=cajero_b).status_code == 404
    assert client.get(f"/api/ventas/{vid}/detalle", headers=cajero_b).status_code == 404
    assert vid not in [x["id"] for x in client.get("/api/ventas", headers=cajero_b).json()]
    hd = client.get("/api/ventas/historial-detallado", headers=cajero_b).json()
    assert vid not in [x["id"] for x in hd]
    # El dueño y el admin sí la ven.
    assert client.get(f"/api/ventas/{vid}", headers=cajero_a).status_code == 200
    assert client.get(f"/api/ventas/{vid}", headers=admin).status_code == 200


def test_cajero_no_ve_arqueo_ajeno_por_id(client, cajero_a, cajero_b):
    caja_a = _asegurar_caja(client, cajero_a)
    r = client.get(f"/api/arqueo/{caja_a['id']}/resumen", headers=cajero_b)
    assert r.status_code == 404
    assert client.get(f"/api/arqueo/{caja_a['id']}/resumen", headers=cajero_a).status_code == 200


def test_venta_fiada_a_cliente_inexistente_404_y_no_descuenta(client, admin):
    p = _crear_producto(client, admin, stock="5")
    _asegurar_caja(client, admin)
    r = _vender(client, admin, [_linea(p, 1)], metodo="cuenta_corriente", cliente_id=99999999)
    assert r.status_code == 404, r.text
    assert _stock(client, admin, p["id"]) == 5


@pytest.mark.xfail(
    reason='BUG: se puede fiar a un cliente inactivo (ventas_service.registrar_venta no mira Cliente.activo)',
    strict=True,
)
def test_venta_fiada_a_cliente_inactivo_se_rechaza(client, admin):
    p = _crear_producto(client, admin, stock="5")
    _asegurar_caja(client, admin)
    cli = _cliente(client, admin)
    db = SessionLocal()
    try:
        db.query(Cliente).filter(Cliente.id == cli["id"]).update({"activo": False})
        db.commit()
    finally:
        db.close()
    r = _vender(client, admin, [_linea(p, 1)], metodo="cuenta_corriente", cliente_id=cli["id"])
    # Un cliente dado de baja no figura en el listado: no se le puede fiar.
    assert r.status_code in (400, 404, 409), r.text
    assert _stock(client, admin, p["id"]) == 5


@pytest.mark.xfail(
    reason="BUG: /ventas/{id}/detalle y /historial-detallado no devuelven `estado`: una venta anulada se ve como 'activa' (routers/ventas.py)",
    strict=True,
)
def test_venta_anulada_figura_anulada_en_el_detalle_y_el_historial(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    v = _vender(client, admin, [_linea(p, 1)]).json()
    assert _anular(client, admin, v["id"]).status_code == 200
    assert client.get(f"/api/ventas/{v['id']}", headers=admin).json()["estado"] == "anulada"
    det = client.get(f"/api/ventas/{v['id']}/detalle", headers=admin).json()
    assert det["estado"] == "anulada"
    hd = client.get("/api/ventas/historial-detallado", headers=admin).json()
    mia = next(x for x in hd if x["id"] == v["id"])
    assert mia["estado"] == "anulada"


def test_venta_anulada_ya_no_suma_al_esperado_de_la_caja(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _caja_nueva(client, admin, "1000")
    v = _vender(client, admin, [_linea(p, 2)]).json()
    assert D(_resumen(client, admin)["total_esperado"]) == 1200
    assert _anular(client, admin, v["id"]).status_code == 200
    assert D(_resumen(client, admin)["total_esperado"]) == 1000


@pytest.mark.xfail(
    reason="BUG: el filtro por cliente usa ilike sin escapar % y _ (ventas_service.listar_ventas): '_' actua como comodin",
    strict=True,
)
def test_venta_filtro_cliente_trata_el_guion_bajo_y_porcentaje_como_texto(client, admin):
    token = uuid.uuid4().hex[:6]
    p = _crear_producto(client, admin, stock="10")
    _asegurar_caja(client, admin)
    literal = _vender(client, admin, [_linea(p, 1)], cliente=f"Ana_{token}").json()
    otro = _vender(client, admin, [_linea(p, 1)], cliente=f"AnaX{token}").json()
    ids = [
        x["id"] for x in client.get("/api/ventas", headers=admin, params={"cliente": f"Ana_{token}"}).json()
    ]
    assert literal["id"] in ids
    assert otro["id"] not in ids  # '_' debe buscarse como guion bajo, no como comodín


def test_venta_filtro_fechas_invalidas_422(client, admin):
    r = client.get("/api/ventas", headers=admin, params={"fecha_desde": "31-02-2024"})
    assert r.status_code == 422
    r = client.get("/api/ventas", headers=admin, params={"fecha_hasta": "ayer"})
    assert r.status_code == 422


def test_venta_filtro_fechas_invertidas_no_explota(client, admin):
    r = client.get(
        "/api/ventas",
        headers=admin,
        params={"fecha_desde": "2030-01-10", "fecha_hasta": "2030-01-01"},
    )
    assert r.status_code == 200 and r.json() == []


# ===========================================================================
# CAJA
# ===========================================================================
def test_caja_monto_inicial_negativo_422(client, cajero_b):
    _cerrar_si_abierta(client, cajero_b)
    r = client.post("/api/arqueo/abrir", headers=cajero_b, json={"monto_inicial": "-100"})
    assert r.status_code == 422
    assert client.get("/api/arqueo/activo", headers=cajero_b).json() is None


def test_caja_abrir_sin_monto_usa_cero_y_con_texto_422(client, cajero_b):
    _cerrar_si_abierta(client, cajero_b)
    assert client.post("/api/arqueo/abrir", headers=cajero_b, json={"monto_inicial": "mucho"}).status_code == 422
    r = client.post("/api/arqueo/abrir", headers=cajero_b, json={})
    assert r.status_code == 201 and D(r.json()["monto_inicial"]) == 0


def test_caja_abrir_dos_veces_409_y_conserva_la_primera(client, cajero_b):
    caja = _caja_nueva(client, cajero_b, "300")
    r = client.post("/api/arqueo/abrir", headers=cajero_b, json={"monto_inicial": "999"})
    assert r.status_code == 409
    act = client.get("/api/arqueo/activo", headers=cajero_b).json()
    assert act["id"] == caja["id"] and D(act["monto_inicial"]) == 300


@pytest.mark.xfail(
    reason="BUG: se puede sacar un egreso mayor al efectivo disponible; el esperado se recorta a 0 y el faltante queda oculto",
    strict=True,
)
def test_caja_egreso_mayor_al_efectivo_disponible_se_rechaza(client, cajero_b):
    _caja_nueva(client, cajero_b, "100")
    r = client.post(
        "/api/arqueo/movimiento",
        headers=cajero_b,
        json={"tipo": "egreso", "monto": "5000", "concepto": "pago proveedor"},
    )
    assert r.status_code in (400, 409, 422), r.text


def test_caja_egreso_que_cabe_en_el_efectivo_ok_y_baja_el_esperado(client, cajero_b):
    _caja_nueva(client, cajero_b, "100")
    r = client.post(
        "/api/arqueo/movimiento",
        headers=cajero_b,
        json={"tipo": "egreso", "monto": "40", "concepto": "gasto"},
    )
    assert r.status_code == 201, r.text
    assert D(_resumen(client, cajero_b)["total_esperado"]) == 60


def test_caja_cierre_con_monto_contado_negativo_422_y_sigue_abierta(client, cajero_b):
    _caja_nueva(client, cajero_b, "100")
    r = client.post("/api/arqueo/cerrar", headers=cajero_b, json={"monto_final": "-1"})
    assert r.status_code == 422
    assert client.get("/api/arqueo/activo", headers=cajero_b).json() is not None


def test_caja_cierre_sin_monto_o_con_texto_422(client, cajero_b):
    _asegurar_caja(client, cajero_b)
    assert client.post("/api/arqueo/cerrar", headers=cajero_b, json={}).status_code == 422
    assert client.post("/api/arqueo/cerrar", headers=cajero_b, json={"monto_final": "abc"}).status_code == 422


def test_caja_cerrar_dos_veces_409(client, cajero_b):
    _caja_nueva(client, cajero_b, "100")
    assert client.post("/api/arqueo/cerrar", headers=cajero_b, json={"monto_final": "100"}).status_code == 200
    assert client.post("/api/arqueo/cerrar", headers=cajero_b, json={"monto_final": "100"}).status_code == 409


def test_caja_un_cajero_no_cierra_la_caja_de_otro(client, cajero_a, cajero_b):
    caja_a = _asegurar_caja(client, cajero_a)
    _cerrar_si_abierta(client, cajero_b)
    r = client.post("/api/arqueo/cerrar", headers=cajero_b, json={"monto_final": "0"})
    assert r.status_code == 409  # B no tiene caja propia que cerrar
    act = client.get("/api/arqueo/activo", headers=cajero_a).json()
    assert act is not None and act["id"] == caja_a["id"]


def test_caja_un_cajero_no_ve_el_historial_de_otro(client, admin, cajero_a, cajero_b):
    caja_b = _caja_nueva(client, cajero_b, "10")
    assert client.post("/api/arqueo/cerrar", headers=cajero_b, json={"monto_final": "10"}).status_code == 200
    ids_a = [x["id"] for x in client.get("/api/arqueo/historial", headers=cajero_a).json()]
    assert caja_b["id"] not in ids_a
    ids_admin = [x["id"] for x in client.get("/api/arqueo/historial", headers=admin).json()]
    assert caja_b["id"] in ids_admin or len(ids_admin) == 200


def test_caja_movimiento_monto_cero_o_negativo_422(client, cajero_b):
    _asegurar_caja(client, cajero_b)
    for monto in ("0", "-10"):
        r = client.post(
            "/api/arqueo/movimiento",
            headers=cajero_b,
            json={"tipo": "ingreso", "monto": monto, "concepto": "x"},
        )
        assert r.status_code == 422, (monto, r.text)


def test_caja_movimiento_tipo_o_metodo_invalido_o_concepto_vacio_422(client, cajero_b):
    _asegurar_caja(client, cajero_b)
    base = {"tipo": "ingreso", "monto": "10", "concepto": "x"}
    for cambio in ({"tipo": "robo"}, {"metodo_pago": "cripto"}, {"concepto": ""}):
        r = client.post("/api/arqueo/movimiento", headers=cajero_b, json={**base, **cambio})
        assert r.status_code == 422, (cambio, r.text)


def test_caja_ventas_con_tarjeta_transferencia_y_fiado_no_suman_al_esperado(client, admin, cajero_b):
    p = _crear_producto(client, admin, precio="100", stock="50")
    cli = _cliente(client, admin)
    _caja_nueva(client, cajero_b, "200")
    assert _vender(client, cajero_b, [_linea(p, 1)], metodo="tarjeta").status_code == 201
    assert _vender(client, cajero_b, [_linea(p, 2)], metodo="transferencia").status_code == 201
    assert _vender(client, cajero_b, [_linea(p, 3)], metodo="cuenta_corriente", cliente_id=cli["id"]).status_code == 201
    assert _vender(client, cajero_b, [_linea(p, 4)], metodo="efectivo").status_code == 201
    res = _resumen(client, cajero_b)
    assert D(res["total_esperado"]) == 600  # 200 inicial + 400 en efectivo
    cierre = client.post("/api/arqueo/cerrar", headers=cajero_b, json={"monto_final": "600"})
    assert cierre.status_code == 200, cierre.text
    c = cierre.json()
    assert D(c["diferencia"]) == 0
    assert D(c["ventas_tarjeta"]) == 100 and D(c["ventas_transferencia"]) == 200
    assert D(c["ventas_credito"]) == 300 and D(c["ventas_efectivo"]) == 400


def test_caja_ingreso_por_tarjeta_no_suma_al_efectivo_esperado(client, cajero_b):
    _caja_nueva(client, cajero_b, "100")
    r = client.post(
        "/api/arqueo/movimiento",
        headers=cajero_b,
        json={"tipo": "ingreso", "monto": "70", "concepto": "cobro", "metodo_pago": "tarjeta"},
    )
    assert r.status_code == 201, r.text
    assert D(_resumen(client, cajero_b)["total_esperado"]) == 100


def test_caja_sobrante_da_diferencia_positiva(client, cajero_b):
    _caja_nueva(client, cajero_b, "100")
    r = client.post("/api/arqueo/cerrar", headers=cajero_b, json={"monto_final": "130"})
    assert r.status_code == 200 and D(r.json()["diferencia"]) == 30


def test_caja_venta_sin_caja_propia_no_usa_la_ajena(client, admin, cajero_a, cajero_b):
    p = _crear_producto(client, admin, stock="5")
    _asegurar_caja(client, cajero_a)
    _cerrar_si_abierta(client, cajero_b)
    r = _vender(client, cajero_b, [_linea(p, 1)])
    assert r.status_code == 400, r.text
    assert _stock(client, admin, p["id"]) == 5


# ===========================================================================
# PRODUCTOS
# ===========================================================================
@pytest.mark.xfail(
    reason='BUG: codigo de barras repetido al crear da 500 (IntegrityError sin traducir) en vez de 409',
    strict=True,
)
def test_producto_codigo_de_barras_duplicado_al_crear_409(client, admin):
    p = _crear_producto(client, admin)
    r = client.post(
        "/api/productos",
        headers=admin,
        json={"nombre": "Otro", "codigo_barras": p["codigo_barras"], "precio": "10"},
    )
    assert r.status_code == 409, r.text


@pytest.mark.xfail(
    reason='BUG: codigo de barras repetido al editar da 500 en vez de 409',
    strict=True,
)
def test_producto_codigo_de_barras_duplicado_al_editar_409(client, admin):
    a = _crear_producto(client, admin)
    b = _crear_producto(client, admin)
    r = client.patch(f"/api/productos/{b['id']}", headers=admin, json={"codigo_barras": a["codigo_barras"]})
    assert r.status_code == 409, r.text
    assert client.get(f"/api/productos/{b['id']}", headers=admin).json()["codigo_barras"] == b["codigo_barras"]


def test_producto_editar_conservando_su_propio_codigo_ok(client, admin):
    a = _crear_producto(client, admin)
    r = client.patch(
        f"/api/productos/{a['id']}",
        headers=admin,
        json={"codigo_barras": a["codigo_barras"], "nombre": "Mismo codigo"},
    )
    assert r.status_code == 200, r.text


def test_producto_dos_productos_sin_codigo_de_barras_conviven(client, admin):
    for _ in range(2):
        r = client.post(
            "/api/productos", headers=admin, json={"nombre": f"Sin cod {uuid.uuid4().hex[:6]}", "precio": "10"}
        )
        assert r.status_code == 201, r.text


@pytest.mark.xfail(
    reason="BUG: codigo_barras '' (campo en blanco) se guarda como texto vacio y el segundo producto da 500 por UNIQUE; deberia normalizarse a NULL",
    strict=True,
)
def test_producto_dos_productos_con_codigo_vacio_conviven(client, admin):
    """Un campo de código dejado en blanco ('') no debe chocar con otro igual."""
    for _ in range(2):
        r = client.post(
            "/api/productos",
            headers=admin,
            json={"nombre": f"Cod vacio {uuid.uuid4().hex[:6]}", "precio": "10", "codigo_barras": ""},
        )
        assert r.status_code == 201, r.text


def test_producto_nombre_vacio_422(client, admin):
    r = client.post("/api/productos", headers=admin, json={"nombre": "", "precio": "10"})
    assert r.status_code == 422


@pytest.mark.xfail(
    reason='BUG: ProductoCreate acepta nombre de solo espacios (min_length no recorta)',
    strict=True,
)
def test_producto_nombre_solo_espacios_se_rechaza(client, admin):
    r = client.post("/api/productos", headers=admin, json={"nombre": "     ", "precio": "10"})
    assert r.status_code in (400, 422), r.text


@pytest.mark.xfail(
    reason='BUG: ProductoUpdate acepta nombre de solo espacios',
    strict=True,
)
def test_producto_editar_nombre_a_solo_espacios_se_rechaza(client, admin):
    p = _crear_producto(client, admin)
    r = client.patch(f"/api/productos/{p['id']}", headers=admin, json={"nombre": "   "})
    assert r.status_code in (400, 422), r.text


def test_producto_precio_cero_o_negativo_422(client, admin):
    for precio in ("0", "-5"):
        r = client.post("/api/productos", headers=admin, json={"nombre": "Pn", "precio": precio})
        assert r.status_code == 422, (precio, r.text)


def test_producto_editar_precio_negativo_422(client, admin):
    p = _crear_producto(client, admin)
    assert client.patch(f"/api/productos/{p['id']}", headers=admin, json={"precio": "-1"}).status_code == 422


def test_producto_stock_o_minimo_o_costo_negativo_al_crear_422(client, admin):
    for campo in ("stock", "stock_minimo", "costo"):
        r = client.post("/api/productos", headers=admin, json={"nombre": "Neg", "precio": "10", campo: "-1"})
        assert r.status_code == 422, (campo, r.text)


def test_producto_costo_mayor_al_precio_se_acepta(client, admin):
    r = client.post(
        "/api/productos", headers=admin, json={"nombre": "Perdida", "precio": "10", "costo": "50"}
    )
    # OJO: vender por debajo del costo es legítimo (liquidación): la API no lo bloquea.
    assert r.status_code == 201, r.text


def test_producto_porcentaje_de_ganancia_absurdo_422(client, admin):
    for pct in ("-5", "5000"):
        r = client.post(
            "/api/productos",
            headers=admin,
            json={"nombre": "Pct", "precio": "10", "porcentaje_ganancia": pct},
        )
        assert r.status_code == 422, (pct, r.text)


def test_producto_tipo_unidad_invalido_422(client, admin):
    r = client.post(
        "/api/productos", headers=admin, json={"nombre": "TU", "precio": "10", "tipo_unidad": "caja"}
    )
    assert r.status_code == 422


def test_producto_nombre_con_caracteres_especiales_y_emoji_ok(client, admin):
    nombre = f"Ñandú 100% \"x\" 'y' _z_ \\ 😀 {uuid.uuid4().hex[:4]}"
    p = _crear_producto(client, admin, nombre=nombre)
    assert p["nombre"] == nombre
    assert client.get(f"/api/productos/{p['id']}", headers=admin).json()["nombre"] == nombre


def test_producto_busqueda_por_codigo_con_caracteres_especiales(client, admin):
    codigo = f"%_'\"\\ñ😀-{uuid.uuid4().hex[:6]}"
    p = _crear_producto(client, admin, codigo_barras=codigo)
    r = client.get(f"/api/productos/codigo/{quote(codigo, safe='')}", headers=admin)
    assert r.status_code == 200, r.text
    assert r.json()["id"] == p["id"]
    # Un comodín no debe encontrar otros productos.
    assert client.get("/api/productos/codigo/%25", headers=admin).status_code == 404
    assert client.get("/api/productos/codigo/_", headers=admin).status_code == 404


def test_producto_filtro_por_categoria_con_comodines_no_explota(client, admin):
    p = _crear_producto(client, admin, categoria="Cat%_'x")
    r = client.get("/api/productos", headers=admin, params={"categoria": "Cat%_'x"})
    assert r.status_code == 200 and p["id"] in [x["id"] for x in r.json()]
    r = client.get("/api/productos", headers=admin, params={"categoria": "%"})
    assert r.status_code == 200
    assert p["id"] not in [x["id"] for x in r.json()]  # '%' es literal en un filtro exacto


def test_producto_listado_con_orden_raro_no_explota(client, admin):
    r = client.get("/api/productos", headers=admin, params={"orden": "precio; DROP TABLE productos", "dir": "xx"})
    assert r.status_code == 200


def test_producto_editar_inexistente_404(client, admin):
    r = client.patch(f"/api/productos/{uuid.uuid4()}", headers=admin, json={"nombre": "x"})
    assert r.status_code == 404


def test_producto_borrar_inexistente_404(client, admin):
    assert client.delete(f"/api/productos/{uuid.uuid4()}", headers=admin).status_code == 404


def test_producto_obtener_con_id_malformado_422(client, admin):
    assert client.get("/api/productos/no-es-uuid", headers=admin).status_code == 422


def test_producto_patch_vacio_400(client, admin):
    p = _crear_producto(client, admin)
    assert client.patch(f"/api/productos/{p['id']}", headers=admin, json={}).status_code == 400


@pytest.mark.xfail(
    reason='BUG: ajustar_stock permite +0.5 en producto por unidad (queda stock 5.5)',
    strict=True,
)
def test_producto_ajuste_de_stock_fraccionario_en_unidad_entera(client, admin):
    p = _crear_producto(client, admin, stock="5", tipo_unidad="unidad")
    r = client.patch(f"/api/productos/{p['id']}/stock", headers=admin, params={"cantidad": "0.5"})
    # Un producto por unidad no puede tener medio ítem: se espera rechazo.
    assert r.status_code in (400, 422), r.text


def test_producto_cajero_no_edita_ni_borra_ni_ajusta_stock(client, admin, cajero_a):
    p = _crear_producto(client, admin)
    assert client.patch(f"/api/productos/{p['id']}", headers=cajero_a, json={"precio": "1"}).status_code == 403
    assert client.delete(f"/api/productos/{p['id']}", headers=cajero_a).status_code == 403
    r = client.patch(f"/api/productos/{p['id']}/stock", headers=cajero_a, params={"cantidad": "5"})
    assert r.status_code == 403
    assert client.get("/api/productos/exportar", headers=cajero_a).status_code in (403, 404)


def test_producto_bajo_stock_incluye_los_que_estan_en_el_minimo(client, admin):
    p = _crear_producto(client, admin, stock="2")  # minimo 2
    r = client.get("/api/productos/bajo-stock", headers=admin)
    assert r.status_code == 200 and p["id"] in [x["id"] for x in r.json()]


def test_importar_archivo_que_no_es_xlsx_400(client, admin):
    r = _importar(client, admin, b"nombre,precio\nX,10\n", nombre="inv.csv")
    assert r.status_code == 400


@pytest.mark.xfail(
    reason="BUG: un .xlsx corrupto da 500 'Error al importar' en vez de 400 con mensaje claro",
    strict=True,
)
def test_importar_xlsx_corrupto_da_400_y_no_500(client, admin):
    r = _importar(client, admin, b"esto no es un zip", nombre="roto.xlsx")
    assert r.status_code in (400, 422), r.text


def test_importar_encabezados_raros_filas_vacias_y_filas_malas(client, admin):
    uid = uuid.uuid4().hex[:6]
    contenido = _xlsx(
        [
            [" Nombre ", "CODIGO_BARRAS", "Precio", "Stock", "Columna Extra"],
            [f"Bueno {uid}", f"IMP-{uid}-1", "12,50", 4, "x"],
            [None, None, None, None, None],
            ["", "", "", "", ""],
            [f"Sin precio {uid}", f"IMP-{uid}-2", None, 1, "x"],
            [f"Precio texto {uid}", f"IMP-{uid}-3", "abc", 1, "x"],
            [None, f"IMP-{uid}-4", 10, 1, "x"],
        ]
    )
    r = _importar(client, admin, contenido)
    assert r.status_code == 200, r.text
    j = r.json()
    assert j["creados"] == 1 and j["actualizados"] == 0
    assert j["omitidos"] == 3
    assert sorted(e["fila"] for e in j["errores"]) == [5, 6, 7]
    p = client.get(f"/api/productos/codigo/IMP-{uid}-1", headers=admin).json()
    assert D(p["precio"]) == D("12.50") and D(p["stock"]) == 4


def test_importar_dos_veces_el_mismo_archivo_actualiza_sin_duplicar(client, admin):
    uid = uuid.uuid4().hex[:6]
    contenido = _xlsx([["nombre", "codigo_barras", "precio", "stock"], [f"Rep {uid}", f"REP-{uid}", 10, 3]])
    r1 = _importar(client, admin, contenido).json()
    r2 = _importar(client, admin, contenido).json()
    assert r1["creados"] == 1 and r2["creados"] == 0 and r2["actualizados"] == 1


def test_importar_solo_encabezado_no_crea_nada(client, admin):
    r = _importar(client, admin, _xlsx([["nombre", "precio"]]))
    assert r.status_code == 200 and r.json()["creados"] == 0


@pytest.mark.xfail(
    reason='BUG: la importacion no valida stock/costo negativos (importar_filas) y los guarda',
    strict=True,
)
def test_importar_stock_o_costo_negativo_se_omite_la_fila(client, admin):
    uid = uuid.uuid4().hex[:6]
    contenido = _xlsx(
        [
            ["nombre", "codigo_barras", "precio", "stock", "costo"],
            [f"StockNeg {uid}", f"NEG-{uid}-1", 10, -5, 1],
            [f"CostoNeg {uid}", f"NEG-{uid}-2", 10, 1, -3],
        ]
    )
    r = _importar(client, admin, contenido)
    assert r.status_code == 200, r.text
    assert r.json()["creados"] == 0 and r.json()["omitidos"] == 2


@pytest.mark.xfail(
    reason='BUG: la importacion no aplica los limites del schema (nombre<=200, precio<=999999999)',
    strict=True,
)
def test_importar_nombre_largo_o_precio_enorme_se_omite_la_fila(client, admin):
    uid = uuid.uuid4().hex[:6]
    contenido = _xlsx(
        [
            ["nombre", "codigo_barras", "precio"],
            ["N" * 500, f"LRG-{uid}-1", 10],
            [f"Enorme {uid}", f"LRG-{uid}-2", 10**12],
        ]
    )
    r = _importar(client, admin, contenido)
    assert r.status_code == 200, r.text
    assert r.json()["creados"] == 0 and r.json()["omitidos"] == 2


def test_importar_cajero_403(client, cajero_a):
    r = _importar(client, cajero_a, _xlsx([["nombre", "precio"], ["x", 1]]))
    assert r.status_code == 403


# ===========================================================================
# USUARIOS / AUTH
# ===========================================================================
def _crear_usuario_api(client, admin, **campos):
    body = {"nombre": "Nuevo", "email": f"n-{uuid.uuid4().hex[:8]}@comercio.test", "password": "secreto123"}
    body.update(campos)
    return client.post("/api/auth/usuarios", headers=admin, json=body)


def test_usuario_email_duplicado_con_mayusculas_y_espacios_409(client, admin):
    email = f"dup-{uuid.uuid4().hex[:8]}@comercio.test"
    assert _crear_usuario_api(client, admin, email=email).status_code == 201
    assert _crear_usuario_api(client, admin, email=email.upper()).status_code == 409
    assert _crear_usuario_api(client, admin, email=f"  {email}  ").status_code == 409
    assert _crear_usuario_api(client, admin, email=email.title()).status_code == 409


def test_usuario_password_corta_400(client, admin):
    for pw in ("", "12345"):
        assert _crear_usuario_api(client, admin, password=pw).status_code == 400, pw


@pytest.mark.xfail(
    reason='BUG: crear_usuario acepta contrasena de solo espacios (len>=6 sin recortar)',
    strict=True,
)
def test_usuario_password_de_solo_espacios_se_rechaza(client, admin):
    r = _crear_usuario_api(client, admin, password="        ")
    assert r.status_code in (400, 422), r.text


@pytest.mark.xfail(
    reason="BUG: crear_usuario solo exige que el correo tenga '@': acepta 'x@'",
    strict=True,
)
def test_usuario_email_sin_formato_valido_se_rechaza(client, admin):
    for email in ("sin-arroba", "", "   ", f"x{uuid.uuid4().hex[:6]}@", "@dominio.test", "a b@c.test"):
        r = _crear_usuario_api(client, admin, email=email)
        assert r.status_code in (400, 422), (email, r.text)


@pytest.mark.xfail(
    reason='BUG: AdminCrearUsuario acepta nombre de solo espacios y guarda nombre_completo vacio',
    strict=True,
)
def test_usuario_nombre_vacio_o_solo_espacios_se_rechaza(client, admin):
    assert _crear_usuario_api(client, admin, nombre="").status_code in (400, 422)
    r = _crear_usuario_api(client, admin, nombre="    ")
    assert r.status_code in (400, 422), r.text


def test_usuario_rol_invalido_al_crear_400(client, admin):
    assert _crear_usuario_api(client, admin, rol="dios").status_code == 400


def test_usuario_cajero_no_crea_usuarios_403(client, cajero_a):
    r = client.post(
        "/api/auth/usuarios",
        headers=cajero_a,
        json={"nombre": "x", "email": "x@x.test", "password": "secreto123"},
    )
    assert r.status_code == 403


def test_usuario_admin_no_puede_desactivarse_a_si_mismo(client, usuarios, admin):
    r = client.patch(f"/api/auth/usuarios/{usuarios['admin']}/estado", headers=admin, params={"activo": "false"})
    assert r.status_code == 400, r.text
    assert client.get("/api/auth/perfil", headers=admin).status_code == 200


@pytest.mark.xfail(
    reason='BUG: cambiar_rol deja que un admin se degrade a si mismo (o al ultimo admin): el sistema puede quedar sin admin',
    strict=True,
)
def test_usuario_admin_no_puede_quitarse_su_propio_rol_de_admin(client, admin):
    """Un admin que se degrada a cajero deja de poder gestionar el sistema."""
    otro_admin = _usuario_nuevo(client, rol="admin")
    r = client.patch(
        f"/api/auth/usuarios/{otro_admin['id']}/rol", headers=otro_admin["headers"], params={"rol": "cajero"}
    )
    assert r.status_code in (400, 403, 409), r.text


def test_usuario_estado_y_rol_de_inexistente_404(client, admin):
    assert client.patch("/api/auth/usuarios/99999999/estado", headers=admin, params={"activo": "false"}).status_code == 404
    assert client.patch("/api/auth/usuarios/99999999/rol", headers=admin, params={"rol": "cajero"}).status_code == 404


def test_usuario_desactivado_no_puede_loguear_y_su_token_viejo_deja_de_servir(client, admin):
    u = _usuario_nuevo(client)
    assert client.get("/api/auth/perfil", headers=u["headers"]).status_code == 200
    r = client.patch(f"/api/auth/usuarios/{u['id']}/estado", headers=admin, params={"activo": "false"})
    assert r.status_code == 200 and r.json()["activo"] is False

    # Token viejo: rechazado (403 "Usuario desactivado").
    assert client.get("/api/auth/perfil", headers=u["headers"]).status_code in (401, 403)
    # Ni siquiera puede operar con caja.
    assert client.get("/api/arqueo/activo", headers=u["headers"]).status_code in (401, 403)
    # Login con la clave correcta: 403 (cuenta desactivada).
    r = client.post("/api/auth/login", data={"username": u["email"], "password": u["password"]})
    assert r.status_code == 403
    # Reactivado, vuelve a entrar.
    client.patch(f"/api/auth/usuarios/{u['id']}/estado", headers=admin, params={"activo": "true"})
    assert client.post("/api/auth/login", data={"username": u["email"], "password": u["password"]}).status_code == 200


def test_usuario_rol_cambiado_rige_de_inmediato_con_el_token_viejo(client, admin):
    u = _usuario_nuevo(client, rol="admin")
    assert client.get("/api/auth/usuarios", headers=u["headers"]).status_code == 200
    r = client.patch(f"/api/auth/usuarios/{u['id']}/rol", headers=admin, params={"rol": "cajero"})
    assert r.status_code == 200
    assert client.get("/api/auth/usuarios", headers=u["headers"]).status_code == 403


def test_token_vencido_malformado_o_de_otro_formato_401(client, usuarios):
    vencido = crear_token_acceso(usuarios["cajero_a"], "cajero", expires_delta=timedelta(minutes=-5))
    assert client.get("/api/auth/perfil", headers={"Authorization": f"Bearer {vencido}"}).status_code == 401
    for malo in ("basura", "a.b.c", "", "null", "Bearer"):
        r = client.get("/api/auth/perfil", headers={"Authorization": f"Bearer {malo}"})
        assert r.status_code == 401, (malo, r.status_code)
    r = client.get("/api/auth/perfil", headers={"Authorization": "Basic abc"})
    assert r.status_code == 401


def test_token_de_usuario_que_ya_no_existe_401(client):
    token = crear_token_acceso(98765432, "admin")
    assert client.get("/api/auth/perfil", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_token_con_sub_no_numerico_401(client):
    token = crear_token_acceso("abc", "admin")
    assert client.get("/api/auth/perfil", headers={"Authorization": f"Bearer {token}"}).status_code == 401


def test_login_con_espacios_y_mayusculas_en_el_email_entra(client, usuarios):
    r = client.post(
        "/api/auth/login", data={"username": f"  {CAJA_A_EMAIL.upper()}  ", "password": CAJERO_PASS}
    )
    assert r.status_code == 200, r.text


def test_login_con_clave_con_espacios_de_mas_falla(client, usuarios):
    # OJO: la contraseña NO se recorta (correcto: los espacios pueden ser parte de la clave).
    r = client.post("/api/auth/login", data={"username": CAJA_A_EMAIL, "password": f" {CAJERO_PASS} "})
    assert r.status_code == 401


def test_login_mensaje_no_revela_si_el_correo_existe(client):
    a = client.post("/api/auth/login", data={"username": f"nadie-{uuid.uuid4().hex[:6]}@x.test", "password": "xxxxxx"})
    u = _usuario_nuevo(client)
    b = client.post("/api/auth/login", data={"username": u["email"], "password": "mala-clave-1"})
    assert a.status_code == b.status_code == 401
    assert a.json() == b.json()


def test_login_bloquea_tras_cinco_fallos_y_no_afecta_a_otros_usuarios(client):
    u = _usuario_nuevo(client)
    otro = _usuario_nuevo(client)
    for _ in range(5):
        assert client.post("/api/auth/login", data={"username": u["email"], "password": "mala"}).status_code == 401
    r = client.post("/api/auth/login", data={"username": u["email"], "password": u["password"]})
    assert r.status_code == 429 and "Retry-After" in r.headers
    # El otro usuario sigue entrando.
    assert client.post("/api/auth/login", data={"username": otro["email"], "password": otro["password"]}).status_code == 200


def test_login_sin_datos_422(client):
    assert client.post("/api/auth/login", data={}).status_code == 422


# ===========================================================================
# CUENTAS CORRIENTES
# ===========================================================================
def test_cliente_nombre_vacio_o_solo_espacios_se_rechaza(client, admin):
    assert client.post("/api/clientes", headers=admin, json={"nombre": ""}).status_code == 422
    r = client.post("/api/clientes", headers=admin, json={"nombre": "    "})
    assert r.status_code in (400, 422), r.text


def test_cliente_duplicado_misma_persona_dos_veces(client, admin):
    nombre = f"Juan Perez {uuid.uuid4().hex[:6]}"
    a = client.post("/api/clientes", headers=admin, json={"nombre": nombre})
    b = client.post("/api/clientes", headers=admin, json={"nombre": nombre.upper()})
    assert a.status_code == 201
    # OJO: se permiten clientes homónimos (pueden ser personas distintas); se distinguen por id.
    assert b.status_code == 201 and a.json()["id"] != b.json()["id"]


def test_cliente_nombre_se_recorta(client, admin):
    r = client.post("/api/clientes", headers=admin, json={"nombre": "  Con Espacios  "})
    assert r.status_code == 201 and r.json()["nombre"] == "Con Espacios"


def test_abono_cero_negativo_o_texto_422(client, admin):
    _asegurar_caja(client, admin)
    cli = _cliente(client, admin)
    for monto in ("0", "-50", "abc"):
        r = client.post(f"/api/clientes/{cli['id']}/abonos", headers=admin, json={"monto": monto})
        assert r.status_code == 422, (monto, r.text)


def test_abono_mayor_a_la_deuda_deja_saldo_cero_y_no_negativo(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    cli = _cliente(client, admin)
    assert _vender(client, admin, [_linea(p, 1)], metodo="cuenta_corriente", cliente_id=cli["id"]).status_code == 201
    r = client.post(f"/api/clientes/{cli['id']}/abonos", headers=admin, json={"monto": "250"})
    assert r.status_code == 201, r.text
    # OJO: el sobrante (150) no queda como saldo a favor: se pierde en el registro de la cuenta.
    assert D(r.json()["saldo_deuda"]) == 0


@pytest.mark.xfail(
    reason="BUG: el abono se registra en la PRIMERA caja abierta del sistema (puede ser la de otro cajero), no en la de quien cobra",
    strict=True,
)
def test_abono_no_se_acredita_en_la_caja_de_otro_usuario(client, admin, cajero_b):
    cli = _cliente(client, admin)
    _cerrar_si_abierta(client, admin)
    _caja_nueva(client, cajero_b, "100")  # caja de B abierta ANTES que la de admin
    _caja_nueva(client, admin, "100")
    antes_b = D(_resumen(client, cajero_b)["ingresos_manuales"])
    r = client.post(f"/api/clientes/{cli['id']}/abonos", headers=admin, json={"monto": "60"})
    assert r.status_code == 201, r.text
    assert D(_resumen(client, cajero_b)["ingresos_manuales"]) == antes_b
    assert D(_resumen(client, admin)["ingresos_manuales"]) == 60


def test_abono_a_cliente_inexistente_404(client, admin):
    _asegurar_caja(client, admin)
    assert client.post("/api/clientes/99999999/abonos", headers=admin, json={"monto": "5"}).status_code == 404


def test_saldo_vuelve_a_cero_al_anular_una_venta_fiada(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    cli = _cliente(client, admin)
    v = _vender(client, admin, [_linea(p, 3)], metodo="cuenta_corriente", cliente_id=cli["id"]).json()
    assert D(client.get(f"/api/clientes/{cli['id']}", headers=admin).json()["saldo_deuda"]) == 300
    a = _anular(client, admin, v["id"])
    assert a.status_code == 200, a.text
    assert D(a.json()["saldo_cc_ajustado"]) == 0
    det = client.get(f"/api/clientes/{cli['id']}", headers=admin).json()
    assert D(det["saldo_deuda"]) == 0
    assert sorted(m["tipo"] for m in det["movimientos"]) == ["abono", "cargo"]
    assert _stock(client, admin, p["id"]) == 10


def test_anular_fiada_con_abono_parcial_no_deja_saldo_negativo_ni_a_favor_perdido(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    cli = _cliente(client, admin)
    v = _vender(client, admin, [_linea(p, 2)], metodo="cuenta_corriente", cliente_id=cli["id"]).json()
    client.post(f"/api/clientes/{cli['id']}/abonos", headers=admin, json={"monto": "80"})
    assert _anular(client, admin, v["id"]).status_code == 200
    saldo = D(client.get(f"/api/clientes/{cli['id']}", headers=admin).json()["saldo_deuda"])
    # OJO: el cliente pagó 80 y la venta se anuló: la deuda queda en 0 y los 80 cobrados no
    # quedan registrados como saldo a favor (no existe ese concepto en el sistema).
    assert saldo == 0


def test_cliente_en_deudores_solo_con_saldo_positivo(client, admin):
    p = _crear_producto(client, admin, precio="100", stock="10")
    _asegurar_caja(client, admin)
    cli = _cliente(client, admin)
    ids = lambda: [c["id"] for c in client.get("/api/clientes", headers=admin, params={"solo_deudores": "true"}).json()]  # noqa: E731
    assert cli["id"] not in ids()
    _vender(client, admin, [_linea(p, 1)], metodo="cuenta_corriente", cliente_id=cli["id"])
    assert cli["id"] in ids()


# ===========================================================================
# REPORTES
# ===========================================================================
def _rep(client, admin, desde, hasta):
    r = client.get("/api/reportes/ventas", headers=admin, params={"fecha_desde": desde, "fecha_hasta": hasta})
    assert r.status_code == 200, r.text
    return r.json()


def test_reporte_periodo_sin_ventas_da_ceros(client, admin):
    j = _rep(client, admin, "2001-01-01", "2001-01-31")
    assert D(j["total_vendido"]) == 0 and j["cantidad_ventas"] == 0 and j["por_metodo_pago"] == {}
    r = client.get(
        "/api/reportes/mas-vendidos", headers=admin, params={"fecha_desde": "2001-01-01", "fecha_hasta": "2001-01-31"}
    )
    assert r.status_code == 200 and r.json() == []


def test_reporte_fechas_invalidas_o_faltantes_422(client, admin):
    for params in (
        {"fecha_desde": "2024-13-45", "fecha_hasta": "2024-01-01"},
        {"fecha_desde": "hoy", "fecha_hasta": "mañana"},
        {"fecha_desde": "2024-01-01"},
        {},
    ):
        r = client.get("/api/reportes/ventas", headers=admin, params=params)
        assert r.status_code == 422, (params, r.text)


@pytest.mark.xfail(
    reason="BUG: con fecha_desde > fecha_hasta devuelve 200 con ceros en vez de avisar que el rango está invertido",
    strict=True,
)
def test_reporte_rango_de_fechas_invertido_se_rechaza(client, admin):
    r = client.get(
        "/api/reportes/ventas",
        headers=admin,
        params={"fecha_desde": "2030-02-01", "fecha_hasta": "2030-01-01"},
    )
    assert r.status_code in (400, 422), r.text


def test_reporte_un_solo_dia_incluye_las_ventas_de_hoy(client, admin):
    hoy = date.today().isoformat()
    p = _crear_producto(client, admin, precio="70", stock="10")
    _asegurar_caja(client, admin)
    antes = _rep(client, admin, hoy, hoy)
    assert _vender(client, admin, [_linea(p, 1)], metodo="transferencia").status_code == 201
    desp = _rep(client, admin, hoy, hoy)
    assert D(desp["total_vendido"]) - D(antes["total_vendido"]) == 70
    assert desp["cantidad_ventas"] == antes["cantidad_ventas"] + 1


@pytest.mark.xfail(
    reason="BUG: reportes_service.resumen_ventas (reportes_service.py ~l.73) no filtra Venta.estado != 'anulada': una venta anulada sigue sumando al total vendido",
    strict=True,
)
def test_reporte_venta_anulada_no_suma_en_el_resumen_de_ventas(client, admin):
    hoy = date.today().isoformat()
    p = _crear_producto(client, admin, precio="500", stock="10")
    _asegurar_caja(client, admin)
    antes = _rep(client, admin, hoy, hoy)
    v = _vender(client, admin, [_linea(p, 2)], metodo="tarjeta").json()
    assert _anular(client, admin, v["id"]).status_code == 200
    desp = _rep(client, admin, hoy, hoy)
    assert D(desp["total_vendido"]) == D(antes["total_vendido"])
    assert desp["cantidad_ventas"] == antes["cantidad_ventas"]
    assert D(desp["por_metodo_pago"].get("tarjeta", 0)) == D(antes["por_metodo_pago"].get("tarjeta", 0))


@pytest.mark.xfail(
    reason="BUG: productos_mas_vendidos (reportes_service.py ~l.100) cuenta ítems de ventas anuladas",
    strict=True,
)
def test_reporte_venta_anulada_no_suma_en_mas_vendidos(client, admin):
    hoy = date.today().isoformat()
    p = _crear_producto(client, admin, precio="500", stock="10")
    _asegurar_caja(client, admin)
    v = _vender(client, admin, [_linea(p, 2)]).json()
    assert _anular(client, admin, v["id"]).status_code == 200
    r = client.get("/api/reportes/mas-vendidos", headers=admin, params={"fecha_desde": hoy, "fecha_hasta": hoy, "limite": 50})
    assert p["id"].replace("-", "") not in [x["producto_id"].replace("-", "") for x in r.json()]


@pytest.mark.xfail(
    reason="BUG: dashboard (reportes_service.py ~l.200) suma ventas anuladas en serie, top y métodos de pago",
    strict=True,
)
def test_reporte_venta_anulada_no_suma_en_el_dashboard(client, admin):
    hoy = date.today().isoformat()
    p = _crear_producto(client, admin, precio="500", stock="10")
    _asegurar_caja(client, admin)

    def hoy_serie():
        j = client.get("/api/reportes/dashboard", headers=admin, params={"agrupacion": "dias", "rango": 7}).json()
        return next(x for x in j["serie_ventas"] if x["periodo"] == hoy)

    antes = hoy_serie()
    v = _vender(client, admin, [_linea(p, 2)]).json()
    assert _anular(client, admin, v["id"]).status_code == 200
    desp = hoy_serie()
    assert D(desp["total"]) == D(antes["total"]) and desp["cantidad"] == antes["cantidad"]


def test_reporte_dashboard_parametros_fuera_de_rango_422(client, admin):
    for params in ({"rango": 31}, {"rango": -1}, {"agrupacion": "semanas"}):
        r = client.get("/api/reportes/dashboard", headers=admin, params=params)
        assert r.status_code == 422, (params, r.text)


def test_reporte_mas_vendidos_limite_absurdo_no_explota(client, admin):
    hoy = date.today().isoformat()
    for limite in (0, -5, 100000):
        r = client.get("/api/reportes/mas-vendidos", headers=admin, params={"fecha_desde": hoy, "fecha_hasta": hoy, "limite": limite})
        assert r.status_code == 200, (limite, r.text)


def test_reporte_cajero_403_en_todos(client, cajero_a):
    hoy = date.today().isoformat()
    for ruta in ("/api/reportes/ventas", "/api/reportes/mas-vendidos"):
        r = client.get(ruta, headers=cajero_a, params={"fecha_desde": hoy, "fecha_hasta": hoy})
        assert r.status_code == 403, ruta
    assert client.get("/api/reportes/dashboard", headers=cajero_a).status_code == 403


# ===========================================================================
# CONFIGURACION
# ===========================================================================
def test_configuracion_valores_invalidos_422_y_no_pisan_el_nombre(client, admin):
    ok = f"Negocio {uuid.uuid4().hex[:6]}"
    assert client.put("/api/configuracion", headers=admin, json={"nombre": ok}).status_code == 200
    for cuerpo in ({}, {"nombre": None}, {"nombre": ""}, {"nombre": "\t \n"}, {"nombre": "x" * 201}, {"nombre": 123}, {"nombre": ["a"]}):
        r = client.put("/api/configuracion", headers=admin, json=cuerpo)
        assert r.status_code == 422, (cuerpo, r.text)
    assert client.get("/api/configuracion", headers=admin).json()["nombre"] == ok


def test_configuracion_nombre_de_200_caracteres_y_emoji_ok(client, admin):
    nombre = "Ñ" * 195 + " 😀"
    r = client.put("/api/configuracion", headers=admin, json={"nombre": nombre})
    assert r.status_code == 200, r.text
    assert client.get("/api/configuracion", headers=admin).json()["nombre"] == nombre


def test_configuracion_sin_token_401_y_cajero_no_cambia(client, cajero_a):
    assert client.get("/api/configuracion").status_code == 401
    assert client.put("/api/configuracion", json={"nombre": "x"}).status_code == 401
    assert client.put("/api/configuracion", headers=cajero_a, json={"nombre": "Hack"}).status_code == 403


def test_configuracion_body_no_json_422(client, admin):
    r = client.put("/api/configuracion", headers={**admin, "Content-Type": "application/json"}, content=b"no es json")
    assert r.status_code == 422
