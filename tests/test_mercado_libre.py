"""Etapa 1B: Mercado Libre contra el simulador (nada sale a internet)."""
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from app import config, services
from app.integraciones import ml, ml_sync
from app.models import Config, MLOrdenPendiente, MLPublicacion, Venta

OWNER = ("duenio@brote.test", "duenio-prueba-1")
LOCAL = ("local@brote.test", "local-prueba-1")


@pytest.fixture()
def falso():
    f = ml.ClienteMLFalso()
    ml.usar_cliente(f)
    yield f
    ml.usar_cliente(None)


@pytest.fixture()
def con_pub(db, prod, falso):
    """10 unidades en stock y una publicación MLA1 ya vinculada al producto (por SKU)."""
    services.registrar_fabricacion(db, prod.id, 10, None)
    falso.agregar_publicacion(ml.item_ml("MLA1", "Panel LED Pro 240W", "pro-240", cantidad=10))
    ml_sync.importar_publicaciones(db, falso)
    return falso


def _orden(falso, oid, items=None, **kw):
    return falso.agregar_orden(ml.orden_ml(oid, items or [("MLA1", 2, 589000)], **kw))


# ------------------------------ órdenes → ventas ------------------------------
def test_orden_nueva_crea_venta_baja_stock_y_sincroniza(db, prod, con_pub):
    _orden(con_pub, 1001)
    assert ml_sync.procesar_orden(db, con_pub.obtener_orden("1001")) == "creada"
    v = db.query(Venta).one()
    assert (v.canal, v.externo_id, v.total, v.estado) == ("ml", "1001", 2 * 589000, "ok")
    assert services.stock_actual(db, prod.id)[prod.id] == 8
    assert con_pub.llamadas == [("MLA1", 8)]  # se avisó a Mercado Libre
    assert db.query(MLPublicacion).one().cantidad_publicada == 8


def test_orden_repetida_no_duplica_nada(db, prod, con_pub):
    _orden(con_pub, 1001)
    assert ml_sync.procesar_orden(db, con_pub.obtener_orden("1001")) == "creada"
    assert ml_sync.procesar_orden(db, con_pub.obtener_orden("1001")) == "duplicada"
    assert db.query(Venta).count() == 1
    assert services.stock_actual(db, prod.id)[prod.id] == 8
    assert len(con_pub.llamadas) == 1


def test_orden_cancelada_devuelve_el_stock_una_sola_vez(db, prod, con_pub):
    _orden(con_pub, 1001)
    ml_sync.procesar_orden(db, con_pub.obtener_orden("1001"))
    _orden(con_pub, 1001, status="cancelled")
    assert ml_sync.procesar_orden(db, con_pub.obtener_orden("1001")) == "cancelada"
    assert ml_sync.procesar_orden(db, con_pub.obtener_orden("1001")) == "ignorada"
    assert services.stock_actual(db, prod.id)[prod.id] == 10
    assert db.query(Venta).one().estado == "cancelada"
    assert con_pub.llamadas == [("MLA1", 8), ("MLA1", 10)]


def test_orden_sin_pagar_se_ignora(db, prod, con_pub):
    _orden(con_pub, 1002, status="payment_required")
    assert ml_sync.procesar_orden(db, con_pub.obtener_orden("1002")) == "ignorada"
    assert db.query(Venta).count() == 0


def test_orden_con_publicacion_sin_mapear_queda_pendiente_hasta_mapear(db, prod, con_pub):
    _orden(con_pub, 1003, [("MLA999", 1, 500000)])
    assert ml_sync.procesar_orden(db, con_pub.obtener_orden("1003")) == "pendiente"
    assert db.query(Venta).count() == 0
    assert services.stock_actual(db, prod.id)[prod.id] == 10
    assert db.query(MLOrdenPendiente).one().estado == "pendiente"
    assert ml_sync.cantidad_pendientes(db) == 1

    pub = db.query(MLPublicacion).filter_by(item_id="MLA999").one()  # quedó creada, sin producto
    assert pub.producto_id is None
    ml_sync.mapear(db, pub.id, prod.id)
    assert ml_sync.reprocesar_pendientes(db) == {"creada": 1}
    assert db.query(Venta).one().externo_id == "1003"
    assert services.stock_actual(db, prod.id)[prod.id] == 9
    assert ml_sync.cantidad_pendientes(db) == 0


def test_mapeo_por_sku_aunque_el_item_id_sea_nuevo(db, prod, con_pub):
    _orden(con_pub, 1004, [("MLA555", 1, 589000, "PRO-240")])  # SKU en mayúsculas
    assert ml_sync.procesar_orden(db, con_pub.obtener_orden("1004")) == "creada"
    assert db.query(MLPublicacion).filter_by(item_id="MLA555").one().producto_id == prod.id


def test_fecha_de_la_orden_se_pasa_a_hora_argentina(db, prod, con_pub):
    _orden(con_pub, 1005, fecha="2026-12-08T15:30:00.000+00:00")
    ml_sync.procesar_orden(db, con_pub.obtener_orden("1005"))
    assert db.query(Venta).one().fecha == datetime(2026, 12, 8, 12, 30)


# ------------------------------ stock hacia Mercado Libre ------------------------------
def test_fabricar_y_contar_actualizan_la_publicacion(db, prod, con_pub):
    services.registrar_fabricacion(db, prod.id, 5, None)
    services.registrar_conteo(db, prod.id, 12, None)
    assert con_pub.llamadas == [("MLA1", 15), ("MLA1", 12)]
    assert con_pub.publicaciones["MLA1"]["available_quantity"] == 12


def test_sin_cambios_no_vuelve_a_llamar(db, prod, con_pub):
    assert ml_sync.sincronizar_producto(db, prod.id) == [("MLA1", "sin cambios")]
    assert con_pub.llamadas == []


def test_stock_negativo_se_publica_como_cero(db, prod, con_pub):
    services.registrar_venta(db, canal="wa", items=[(prod.id, 14, None)])
    assert con_pub.llamadas[-1] == ("MLA1", 0)


def test_varias_publicaciones_por_producto(db, prod, falso):
    services.registrar_fabricacion(db, prod.id, 6, None)
    falso.agregar_publicacion(ml.item_ml("MLA1", "Panel LED Pro 240W", "pro-240", cantidad=0))
    falso.agregar_publicacion(ml.item_ml("MLA2", "Panel LED Pro 240W oferta", "pro-240", cantidad=0))
    ml_sync.importar_publicaciones(db, falso)
    assert ml_sync.sincronizar_todo(db) == 2
    assert sorted(falso.llamadas) == [("MLA1", 6), ("MLA2", 6)]


def test_full_y_variantes_se_informan_pero_no_se_tocan(db, prod, falso):
    services.registrar_fabricacion(db, prod.id, 6, None)
    falso.agregar_publicacion(ml.item_ml("MLF", "Full", "pro-240", cantidad=3, full=True))
    falso.agregar_publicacion(ml.item_ml("MLV", "Variantes", "pro-240", cantidad=3, variantes=True))
    ml_sync.importar_publicaciones(db, falso)
    pubs = {p.item_id: p for p in db.query(MLPublicacion)}
    assert pubs["MLF"].es_full and pubs["MLV"].tiene_variantes
    services.registrar_fabricacion(db, prod.id, 1, None)
    assert falso.llamadas == []
    assert pubs["MLF"].sync_resultado.startswith("omitida") and pubs["MLV"].sync_resultado.startswith("omitida")
    assert falso.publicaciones["MLF"]["available_quantity"] == 3


def test_si_mercado_libre_falla_la_venta_igual_se_guarda(db, prod, con_pub):
    con_pub.falla = True
    v, creada = services.registrar_venta(db, canal="wa", items=[(prod.id, 1, None)])
    assert creada and services.stock_actual(db, prod.id)[prod.id] == 9
    assert db.query(MLPublicacion).one().sync_resultado.startswith("error")


# ------------------------------ tokens y firma ------------------------------
def test_tokens_se_guardan_cifrados(db, falso):
    ml.guardar_tokens(db, falso.intercambiar_codigo("SIMULADOR"))
    for clave in ("ml_access_token", "ml_refresh_token"):
        assert db.get(Config, clave).valor not in ("sim-access", "sim-refresh")
        assert "sim-" not in db.get(Config, clave).valor
    t = ml.leer_tokens(db)
    assert (t["access_token"], t["refresh_token"]) == ("sim-access", "sim-refresh")
    assert ml.conectado(db)


def test_token_vencido_se_renueva_con_el_refresh(db, falso):
    ml.guardar_tokens(db, falso.intercambiar_codigo("SIMULADOR"))
    assert ml.token_valido(db, falso) == "sim-access"
    db.get(Config, "ml_expira").valor = (datetime.now(timezone.utc) - timedelta(minutes=1)).isoformat()
    db.commit()
    assert ml.token_valido(db, falso) == "sim-access-2"
    assert ml.leer_tokens(db)["refresh_token"] == "sim-refresh-2"


def test_token_con_otra_clave_no_se_puede_leer(db, falso, monkeypatch):
    ml.guardar_tokens(db, falso.intercambiar_codigo("SIMULADOR"))
    monkeypatch.setattr(config, "ML_CRYPT_KEY", "otra-clave")
    with pytest.raises(ml.ErrorML):
        ml.leer_tokens(db)


def test_firma_del_webhook():
    firma = ml.firmar("secreto", "1001", "req-1", "1700000000")
    cab = f"ts=1700000000,v1={firma}"
    assert ml.verificar_firma("secreto", cab, "1001", "req-1")
    assert not ml.verificar_firma("secreto", cab, "1002", "req-1")  # otra orden
    assert not ml.verificar_firma("otro", cab, "1001", "req-1")
    assert not ml.verificar_firma("", cab, "1001", "req-1")  # sin secreto configurado nada pasa
    assert not ml.verificar_firma("secreto", "", "1001", "req-1")
    assert not ml.verificar_firma("secreto", "basura", "1001", "req-1")


# ------------------------------ webhook ------------------------------
def _headers(oid, secreto="s3cret", req="req-1", ts="1700000000"):
    return {"x-signature": f"ts={ts},v1={ml.firmar(secreto, str(oid), req, ts)}", "x-request-id": req}


def _notif(oid, topic="orders_v2"):
    return {"topic": topic, "resource": f"/orders/{oid}", "user_id": 1}


@pytest.fixture()
def secreto(monkeypatch):
    monkeypatch.setattr(config, "ML_WEBHOOK_SECRET", "s3cret")


def test_webhook_crea_la_venta_y_repetido_no_duplica(client, db, prod, con_pub, secreto):
    _orden(con_pub, 2001)
    r = client.post("/webhooks/ml", json=_notif(2001), headers=_headers(2001))
    assert (r.status_code, r.json()) == (200, {"estado": "creada"})
    r = client.post("/webhooks/ml", json=_notif(2001), headers=_headers(2001))
    assert (r.status_code, r.json()) == (200, {"estado": "duplicada"})
    assert db.query(Venta).count() == 1
    assert services.stock_actual(db, prod.id)[prod.id] == 8
    assert con_pub.llamadas == [("MLA1", 8)]


def test_webhook_rechaza_firma_mala_o_ausente(client, db, con_pub, secreto):
    _orden(con_pub, 2002)
    assert client.post("/webhooks/ml", json=_notif(2002)).status_code == 401
    assert client.post("/webhooks/ml", json=_notif(2002), headers=_headers(2002, secreto="otro")).status_code == 401
    assert client.post("/webhooks/ml", json=_notif(2003), headers=_headers(2002)).status_code == 401
    assert db.query(Venta).count() == 0


def test_webhook_sin_secreto_configurado_rechaza_todo(client, db, con_pub, monkeypatch):
    monkeypatch.setattr(config, "ML_WEBHOOK_SECRET", "")
    _orden(con_pub, 2004)
    assert client.post("/webhooks/ml", json=_notif(2004), headers=_headers(2004, secreto="")).status_code == 401
    assert db.query(Venta).count() == 0


def test_webhook_ignora_otros_topicos_y_valida_el_formato(client, con_pub, secreto):
    assert client.post("/webhooks/ml", json=_notif(1, "items")).json() == {"estado": "ignorada"}
    r = client.post("/webhooks/ml", json={"topic": "orders_v2", "resource": "/algo/raro"})
    assert r.status_code == 400


def test_webhook_devuelve_503_si_mercado_libre_falla(client, db, con_pub, secreto):
    con_pub.falla = True
    _orden(con_pub, 2005)
    r = client.post("/webhooks/ml", json=_notif(2005), headers=_headers(2005))
    assert r.status_code == 503  # Mercado Libre reintenta
    assert db.query(Venta).count() == 0


# ------------------------------ pantalla de mapeo ------------------------------
def test_pantalla_ml_solo_para_el_duenio(login, client):
    login(*LOCAL)
    assert client.get("/ml").status_code == 403
    assert 'href="/ml"' not in client.get("/").text


def test_importar_y_mapear_desde_la_pantalla(login, client, token, db, prod, falso):
    falso.agregar_publicacion(ml.item_ml("MLA10", "Panel sin SKU", None, cantidad=0))
    falso.agregar_publicacion(ml.item_ml("MLA11", "Panel LED Pro 240W", "pro-240", cantidad=0))
    services.registrar_fabricacion(db, prod.id, 4, None)
    login(*OWNER)
    r = client.post("/ml/importar", data={"csrf": token("/ml")})
    assert r.status_code == 303
    pubs = {p.item_id: p for p in db.query(MLPublicacion)}
    assert pubs["MLA11"].producto_id == prod.id and pubs["MLA10"].producto_id is None
    html = client.get("/ml").text
    assert "MLA10" in html and "MLA11" in html and "sin vincular" in html

    r = client.post(f"/ml/{pubs['MLA10'].id}/mapear", data={"csrf": token("/ml"), "producto_id": str(prod.id)})
    assert r.status_code == 303
    db.expire_all()
    assert db.get(MLPublicacion, pubs["MLA10"].id).producto_id == prod.id
    assert falso.publicaciones["MLA10"]["available_quantity"] == 4  # se publicó el stock

    r = client.post(f"/ml/{pubs['MLA10'].id}/mapear", data={"csrf": token("/ml"), "producto_id": ""})
    db.expire_all()
    assert db.get(MLPublicacion, pubs["MLA10"].id).producto_id is None


def test_mapear_exige_csrf(login, client, db, prod, falso):
    falso.agregar_publicacion(ml.item_ml("MLA10", "Panel", None))
    ml_sync.importar_publicaciones(db, falso)
    login(*OWNER)
    pub = db.query(MLPublicacion).one()
    assert client.post(f"/ml/{pub.id}/mapear", data={"producto_id": str(prod.id)}).status_code == 403


def test_conectar_con_el_simulador_guarda_tokens(login, client, token, db, falso):
    login(*OWNER)
    r = client.post("/ml/conectar", data={"csrf": token("/ml")})
    assert r.status_code == 303 and r.headers["location"].startswith("/ml/callback?code=SIMULADOR&state=")
    r = client.get(r.headers["location"])
    assert r.status_code == 303 and r.headers["location"] == "/ml"
    db.expire_all()
    assert ml.conectado(db)


def test_callback_con_state_incorrecto_se_rechaza(login, client, token, db, falso):
    login(*OWNER)
    client.post("/ml/conectar", data={"csrf": token("/ml")})
    assert client.get("/ml/callback?code=SIMULADOR&state=falso").status_code == 403
    assert not ml.conectado(db)


# ------------------------------ cliente real (con transporte falso) ------------------------------
def test_cliente_real_actualiza_el_stock_con_el_formato_de_la_api():
    vistos = []

    def responder(req: httpx.Request) -> httpx.Response:
        vistos.append(req)
        return httpx.Response(200, json={"id": "MLA1"})

    c = ml.ClienteMLReal(token_fn=lambda: "tok", transport=httpx.MockTransport(responder))
    c.actualizar_stock("MLA1", 7)
    r = vistos[0]
    assert (r.method, r.url.path, r.headers["authorization"]) == ("PUT", "/items/MLA1", "Bearer tok")
    assert json.loads(r.content) == {"available_quantity": 7}


def test_cliente_real_convierte_los_errores_en_errorml():
    c = ml.ClienteMLReal(token_fn=lambda: "tok", transport=httpx.MockTransport(lambda r: httpx.Response(403, text="no")))
    with pytest.raises(ml.ErrorML):
        c.actualizar_stock("MLA1", 1)
    with pytest.raises(ml.ErrorML):
        ml.ClienteMLReal().obtener_orden("1")  # sin conectar
