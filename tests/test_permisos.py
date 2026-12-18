"""Login, permisos por rol, CSRF y pantallas."""
import re

import pytest

from app import services

DUENIO = ("duenio@brote.test", "duenio-prueba-1")
LOCAL = ("local@brote.test", "local-prueba-1")


@pytest.fixture()
def con_datos(db, prod):
    services.registrar_fabricacion(db, prod.id, 10, None)
    v, _ = services.registrar_venta(db, canal="wa", items=[(prod.id, 2, None)], cliente="Cliente de prueba")
    return prod, v


@pytest.mark.parametrize("url", ["/", "/cargar", "/stock", "/ventas", "/export/stock.csv", "/export/ventas.csv"])
def test_sin_login_redirige(client, url):
    r = client.get(url)
    assert r.status_code == 303 and r.headers["location"] == "/login"


def test_login_incorrecto(client, token):
    r = client.post("/login", data={"email": DUENIO[0], "password": "mala", "csrf": token("/login")})
    assert r.status_code == 401


def test_login_sin_csrf_se_rechaza(client):
    client.get("/login")
    assert client.post("/login", data={"email": DUENIO[0], "password": DUENIO[1]}).status_code == 403


def test_las_contrasenas_estan_hasheadas(db):
    from app.models import Usuario

    for u in db.query(Usuario):
        assert u.hash_password.startswith("$argon2")


def test_duenio_ve_los_montos(login, con_datos):
    c = login(*DUENIO)
    html = c.get("/").text
    assert "$ 1,2 M" in html  # 2 × 589.000 = 1.178.000
    assert "Valor en stock" in c.get("/stock").text
    assert "$ 1.178.000" in c.get("/ventas").text


def test_local_no_ve_montos_ni_valor_de_stock(login, con_datos):
    c = login(*LOCAL)
    resumen = c.get("/").text
    assert "$ " not in resumen and "Pesos" not in resumen
    assert "2 u." in resumen  # ve unidades
    stock = c.get("/stock").text
    assert "Valor en stock" not in stock and "$ " not in stock
    ventas = c.get("/ventas").text
    assert "1.178.000" not in ventas and "Total" not in ventas
    assert "Cancelar" not in ventas
    cargar = c.get("/cargar").text
    assert "Guardar venta" in cargar


def test_local_no_puede_cancelar_ni_exportar_ventas(login, con_datos, token):
    _, venta = con_datos
    c = login(*LOCAL)
    assert c.post(f"/ventas/{venta.id}/cancelar", data={"csrf": token("/ventas")}).status_code == 403
    assert c.get("/export/ventas.csv").status_code == 403
    assert c.get("/export/ventas.xlsx").status_code == 403


def test_export_de_stock_del_local_no_tiene_valores(login, con_datos):
    csv_local = login(*LOCAL).get("/export/stock.csv").text
    assert "valor_en_stock" not in csv_local and "precio_lista" not in csv_local
    assert "Panel LED Pro 240W" in csv_local


def test_duenio_exporta_csv_y_xlsx(login, con_datos):
    c = login(*DUENIO)
    r = c.get("/export/ventas.csv")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert "Cliente de prueba" in r.text and "Panel LED Pro 240W" in r.text and "1178000" in r.text
    x = c.get("/export/ventas.xlsx")
    assert x.status_code == 200 and x.content[:2] == b"PK"  # un .xlsx es un zip
    s = c.get("/export/stock.xlsx")
    assert s.status_code == 200 and s.content[:2] == b"PK"
    assert "valor_en_stock" in c.get("/export/stock.csv").text


def test_post_sin_csrf_se_rechaza(login, con_datos):
    prod, venta = con_datos
    c = login(*DUENIO)
    assert c.post(f"/ventas/{venta.id}/cancelar", data={}).status_code == 403
    assert c.post("/cargar", data={"producto_id": prod.id, "cantidad": 1, "canal": "wa"}).status_code == 403


def test_duenio_cancela_desde_la_pantalla(login, con_datos, token, db):
    prod, venta = con_datos
    c = login(*DUENIO)
    r = c.post(f"/ventas/{venta.id}/cancelar", data={"csrf": token("/ventas")})
    assert r.status_code == 303
    assert services.stock_actual(db, prod.id)[prod.id] == 10
    assert "cancelada" in c.get("/ventas").text


def test_cargar_venta_y_aviso_de_sobreventa(login, con_datos, token, db):
    prod, _ = con_datos  # stock 8
    c = login(*LOCAL)
    datos = {"producto_id": prod.id, "cantidad": 9, "canal": "local", "precio": "", "csrf": token("/cargar")}
    r = c.post("/cargar", data=datos)  # 9 > 8: avisa y no guarda
    assert r.status_code == 200 and "en el sistema hay 8" in r.text
    assert services.stock_actual(db, prod.id)[prod.id] == 8
    r = c.post("/cargar", data={**datos, "forzar": "1"})  # confirmada: guarda
    assert r.status_code == 303
    assert services.stock_actual(db, prod.id)[prod.id] == -1
    r = c.post("/cargar", data={**datos, "cantidad": 1})
    assert r.status_code == 200 and "Guardar igual" in r.text  # sin stock: vuelve a avisar
    assert services.stock_actual(db, prod.id)[prod.id] == -1



def test_cargar_no_acepta_canal_ml(login, con_datos, token):
    prod, _ = con_datos
    c = login(*DUENIO)
    r = c.post("/cargar", data={"producto_id": prod.id, "cantidad": 1, "canal": "ml", "csrf": token("/cargar")})
    assert r.status_code == 400


def test_fabricados_y_conteo_desde_la_pantalla(login, con_datos, token, db):
    prod, _ = con_datos
    c = login(*LOCAL)
    t = token("/stock")
    assert c.post(f"/stock/{prod.id}/fabricados", data={"cantidad": "5", "csrf": t}).status_code == 303
    assert services.stock_actual(db, prod.id)[prod.id] == 13
    assert c.post(f"/stock/{prod.id}/conteo", data={"cantidad": "12", "csrf": t}).status_code == 303
    assert services.stock_actual(db, prod.id)[prod.id] == 12


def test_filtros_de_ventas(login, con_datos):
    c = login(*DUENIO)
    assert "Cliente de prueba" in c.get("/ventas?canal=wa").text
    assert "Cliente de prueba" not in c.get("/ventas?canal=local").text
    assert "Cliente de prueba" not in c.get("/ventas?estado=cancelada").text


def test_logout(login, token):
    c = login(*DUENIO)
    assert c.post("/logout", data={"csrf": token("/")}).status_code == 303
    assert c.get("/").status_code == 303
