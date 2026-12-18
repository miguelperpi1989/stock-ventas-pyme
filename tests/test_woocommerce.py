"""Etapa 1C: WooCommerce contra mocks (nada sale a internet)."""
import json
from datetime import datetime

import httpx
import pytest

from app import config, services
from app.integraciones import woo, woo_sync
from app.models import Venta, WooOrdenPendiente

SECRETO = "s3cret-woo"


@pytest.fixture()
def falso():
    f = woo.ClienteWooFalso()
    woo.usar_cliente(f)
    yield f
    woo.usar_cliente(None)


@pytest.fixture()
def con_stock(db, prod):
    services.registrar_fabricacion(db, prod.id, 10, None)
    return prod


def _pedido(oid=3001, items=None, **kw):
    return woo.pedido_woo(oid, items or [(77, 2, 589000, "pro-240")], **kw)


# ------------------------------ firma ------------------------------
def test_firma_del_webhook():
    cuerpo = b'{"id": 1}'
    f = woo.firmar("secreto", cuerpo)
    assert woo.verificar_firma("secreto", f, cuerpo)
    assert not woo.verificar_firma("secreto", f, b'{"id": 2}')  # cuerpo alterado
    assert not woo.verificar_firma("otro", f, cuerpo)
    assert not woo.verificar_firma("", f, cuerpo)  # sin secreto configurado nada pasa
    assert not woo.verificar_firma("secreto", "", cuerpo)


# ------------------------------ pedidos → ventas ------------------------------
def test_pedido_nuevo_crea_venta_y_baja_stock(db, con_stock):
    assert woo_sync.procesar_orden(db, _pedido()) == "creada"
    v = db.query(Venta).one()
    assert (v.canal, v.externo_id, v.total, v.estado) == ("web", "3001", 2 * 589000, "ok")
    assert services.stock_actual(db, con_stock.id)[con_stock.id] == 8


def test_pedido_repetido_no_duplica_nada(db, con_stock):
    assert woo_sync.procesar_orden(db, _pedido()) == "creada"
    assert woo_sync.procesar_orden(db, _pedido()) == "duplicada"
    assert woo_sync.procesar_orden(db, _pedido(status="completed")) == "duplicada"  # order.updated
    assert db.query(Venta).count() == 1
    assert services.stock_actual(db, con_stock.id)[con_stock.id] == 8


def test_pedido_sin_pagar_se_ignora_y_despues_se_vende(db, con_stock):
    assert woo_sync.procesar_orden(db, _pedido(status="pending")) == "ignorada"
    assert woo_sync.procesar_orden(db, _pedido(status="on-hold")) == "ignorada"
    assert db.query(Venta).count() == 0
    assert woo_sync.procesar_orden(db, _pedido(status="processing")) == "creada"


@pytest.mark.parametrize("estado", ["cancelled", "refunded", "failed"])
def test_pedido_cancelado_devuelve_el_stock_una_sola_vez(db, con_stock, estado):
    woo_sync.procesar_orden(db, _pedido())
    assert woo_sync.procesar_orden(db, _pedido(status=estado)) == "cancelada"
    assert woo_sync.procesar_orden(db, _pedido(status=estado)) == "ignorada"
    assert services.stock_actual(db, con_stock.id)[con_stock.id] == 10
    assert db.query(Venta).one().estado == "cancelada"


def test_cancelar_algo_que_nunca_se_vendio_no_hace_nada(db, con_stock):
    assert woo_sync.procesar_orden(db, _pedido(status="cancelled")) == "ignorada"
    assert db.query(Venta).count() == 0


# ------------------------------ mapeo ------------------------------
def test_mapeo_por_sku_sin_importar_mayusculas_y_queda_aprendido(db, con_stock):
    p = _pedido(items=[(77, 1, 589000, "PRO-240")])
    assert woo_sync.procesar_orden(db, p) == "creada"
    assert con_stock.woo_product_id == "77"


def test_mapeo_por_id_de_producto_sin_sku(db, con_stock):
    woo_sync.mapear(db, con_stock.id, "88")
    p = _pedido(items=[(88, 1, 589000)])
    assert woo_sync.procesar_orden(db, p) == "creada"
    assert db.query(Venta).one().items[0].producto_id == con_stock.id


def test_pedido_sin_producto_vinculado_queda_pendiente_hasta_mapear(db, con_stock):
    p = _pedido(5001, items=[(99, 1, 500000)])
    assert woo_sync.procesar_orden(db, p) == "pendiente"
    assert db.query(Venta).count() == 0
    assert services.stock_actual(db, con_stock.id)[con_stock.id] == 10
    assert woo_sync.cantidad_pendientes(db) == 1

    woo_sync.mapear(db, con_stock.id, "99")
    assert woo_sync.reprocesar_pendientes(db) == {"creada": 1}
    assert db.query(Venta).one().externo_id == "5001"
    assert woo_sync.cantidad_pendientes(db) == 0
    assert db.query(WooOrdenPendiente).one().estado == "resuelta"


def test_pedido_mixto_no_crea_venta_a_medias(db, con_stock):
    p = _pedido(5002, items=[(77, 1, 589000, "pro-240"), (99, 1, 500000)])
    assert woo_sync.procesar_orden(db, p) == "pendiente"
    assert db.query(Venta).count() == 0


def test_fecha_utc_pasa_a_hora_argentina(db, con_stock):
    woo_sync.procesar_orden(db, _pedido(fecha="2026-12-08T15:30:00"))
    assert db.query(Venta).one().fecha == datetime(2026, 12, 8, 12, 30)


# ------------------------------ webhook ------------------------------
def _post(client, orden, secreto=SECRETO, topic="order.created", cuerpo=None, firma=None):
    cuerpo = cuerpo if cuerpo is not None else json.dumps(orden).encode()
    headers = {
        "x-wc-webhook-signature": firma if firma is not None else woo.firmar(secreto, cuerpo),
        "x-wc-webhook-topic": topic,
        "content-type": "application/json",
    }
    return client.post("/webhooks/woo", content=cuerpo, headers=headers)


@pytest.fixture()
def secreto(monkeypatch):
    monkeypatch.setattr(config, "WOO_WEBHOOK_SECRET", SECRETO)


def test_webhook_crea_la_venta_y_repetido_no_duplica(client, db, con_stock, secreto):
    r = _post(client, _pedido())
    assert (r.status_code, r.json()) == (200, {"estado": "creada"})
    r = _post(client, _pedido(), topic="order.updated")
    assert (r.status_code, r.json()) == (200, {"estado": "duplicada"})
    assert db.query(Venta).count() == 1
    assert services.stock_actual(db, con_stock.id)[con_stock.id] == 8


def test_webhook_order_updated_cancelado(client, db, con_stock, secreto):
    _post(client, _pedido())
    r = _post(client, _pedido(status="cancelled"), topic="order.updated")
    assert r.json() == {"estado": "cancelada"}
    assert services.stock_actual(db, con_stock.id)[con_stock.id] == 10


def test_webhook_rechaza_firma_mala_o_ausente(client, db, con_stock, secreto):
    assert _post(client, _pedido(), firma="").status_code == 401
    assert _post(client, _pedido(), secreto="otro").status_code == 401
    cuerpo = json.dumps(_pedido()).encode()
    firma = woo.firmar(SECRETO, cuerpo)
    alterado = json.dumps(_pedido(items=[(77, 9, 1, "pro-240")])).encode()
    assert _post(client, None, cuerpo=alterado, firma=firma).status_code == 401
    assert db.query(Venta).count() == 0


def test_webhook_sin_secreto_configurado_rechaza_todo(client, db, con_stock, monkeypatch):
    monkeypatch.setattr(config, "WOO_WEBHOOK_SECRET", "")
    assert _post(client, _pedido(), secreto="").status_code == 401
    assert db.query(Venta).count() == 0


def test_webhook_ignora_otros_topicos_y_el_ping(client, db, secreto):
    assert _post(client, _pedido(), topic="product.updated").json() == {"estado": "ignorada"}
    ping = b"webhook_id=5"  # WooCommerce manda esto, firmado, al crear el webhook
    assert _post(client, None, topic="", cuerpo=ping).json() == {"estado": "ignorada"}
    assert db.query(Venta).count() == 0


def test_webhook_valida_el_formato(client, secreto):
    assert _post(client, None, cuerpo=b"no es json").status_code == 400
    assert _post(client, None, cuerpo=b'{"sin_id": 1}').status_code == 400
    sin_cantidad = b'{"id": 1, "status": "processing", "line_items": [{"product_id": 77, "sku": "pro-240"}]}'
    assert _post(client, None, cuerpo=sin_cantidad).status_code == 400


# ------------------------------ stock hacia WooCommerce (opcional) ------------------------------
def test_stock_no_se_publica_con_el_flag_apagado(db, con_stock, falso):
    woo_sync.mapear(db, con_stock.id, "77")
    services.registrar_fabricacion(db, con_stock.id, 1, None)
    assert falso.llamadas == []


def test_stock_se_publica_con_el_flag_prendido(db, con_stock, falso, monkeypatch):
    monkeypatch.setattr(config, "WOO_SYNC_STOCK", True)
    woo_sync.mapear(db, con_stock.id, "77")
    woo_sync.procesar_orden(db, _pedido())
    assert falso.llamadas == [("77", 8)]
    services.registrar_conteo(db, con_stock.id, 12, None)
    assert falso.stock["77"] == 12


def test_stock_negativo_se_publica_como_cero_y_sin_vincular_no_llama(db, con_stock, falso, monkeypatch):
    monkeypatch.setattr(config, "WOO_SYNC_STOCK", True)
    services.registrar_venta(db, canal="wa", items=[(con_stock.id, 1, None)])
    assert falso.llamadas == []  # sin woo_product_id
    woo_sync.mapear(db, con_stock.id, "77")
    services.registrar_venta(db, canal="wa", items=[(con_stock.id, 14, None)])
    assert falso.llamadas[-1] == ("77", 0)


def test_si_woocommerce_falla_la_venta_igual_se_guarda(db, con_stock, falso, monkeypatch):
    monkeypatch.setattr(config, "WOO_SYNC_STOCK", True)
    woo_sync.mapear(db, con_stock.id, "77")
    falso.falla = True
    assert woo_sync.procesar_orden(db, _pedido()) == "creada"
    assert services.stock_actual(db, con_stock.id)[con_stock.id] == 8
    assert woo_sync.sincronizar_producto(db, con_stock.id).startswith("error")


# ------------------------------ cliente real (transporte falso) ------------------------------
def test_cliente_real_actualiza_el_stock_con_el_formato_de_la_api():
    vistos = []

    def responder(req: httpx.Request) -> httpx.Response:
        vistos.append(req)
        return httpx.Response(200, json={"id": 77})

    c = woo.ClienteWooReal("https://tienda.test", "ck_x", "cs_x", transport=httpx.MockTransport(responder))
    c.actualizar_stock("77", 7)
    r = vistos[0]
    assert (r.method, r.url.path) == ("PUT", "/wp-json/wc/v3/products/77")
    assert r.headers["authorization"].startswith("Basic ")
    assert json.loads(r.content) == {"manage_stock": True, "stock_quantity": 7}


def test_cliente_real_convierte_los_errores_en_errorwoo():
    c = woo.ClienteWooReal("https://tienda.test", "k", "s", transport=httpx.MockTransport(lambda r: httpx.Response(401, text="no")))
    with pytest.raises(woo.ErrorWoo):
        c.actualizar_stock("77", 1)
