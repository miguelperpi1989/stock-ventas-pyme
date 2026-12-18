"""Cálculo de stock (suma de movimientos) y de cobertura."""
from datetime import datetime, timedelta

import pytest

from app import services
from app.models import Producto, StockMov


def test_stock_es_la_suma_de_movimientos(db, prod):
    assert services.stock_actual(db, prod.id)[prod.id] == 0
    services.registrar_fabricacion(db, prod.id, 10, None)
    services.registrar_venta(db, canal="wa", items=[(prod.id, 3, None)])
    assert services.stock_actual(db, prod.id)[prod.id] == 7
    suma = sum(m.cantidad for m in db.query(StockMov).filter_by(producto_id=prod.id))
    assert suma == 7


def test_conteo_registra_la_diferencia(db, prod):
    services.registrar_fabricacion(db, prod.id, 10, None)
    assert services.registrar_conteo(db, prod.id, 8, None) == -2
    assert services.stock_actual(db, prod.id)[prod.id] == 8
    mov = db.query(StockMov).filter_by(tipo="conteo").one()
    assert mov.cantidad == -2
    # contar lo mismo no genera movimiento
    assert services.registrar_conteo(db, prod.id, 8, None) == 0
    assert db.query(StockMov).filter_by(tipo="conteo").count() == 1


def test_cantidades_invalidas(db, prod):
    with pytest.raises(services.ErrorNegocio):
        services.registrar_fabricacion(db, prod.id, 0, None)
    with pytest.raises(services.ErrorNegocio):
        services.registrar_conteo(db, prod.id, -1, None)
    with pytest.raises(services.ErrorNegocio):
        services.registrar_venta(db, canal="wa", items=[(prod.id, 0, None)])


@pytest.mark.parametrize(
    "stock,por_dia,clase",
    [
        (14, 1, "st-rojo"),  # 14 días < 15
        (15, 1, "st-amarillo"),  # justo 15 ya no es rojo
        (29, 1, "st-amarillo"),
        (30, 1, "st-verde"),  # justo 30 ya es verde
        (0, 1, "st-rojo"),
        (50, 0, "st-nada"),  # sin ventas no hay cobertura
    ],
)
def test_semaforo_de_cobertura(stock, por_dia, clase):
    assert services.cobertura(stock, por_dia, 15, 30).clase == clase


def test_cobertura_en_dias():
    e = services.cobertura(20, 2)  # 20 / 2 = 10 días
    assert e.dias == 10 and e.dias_txt == "10 días"
    assert services.cobertura(1, 4).dias_txt == "menos de 1 día"


def test_ritmo_de_venta_30_dias_y_canceladas_no_cuentan(db, prod):
    ahora = datetime(2026, 12, 8, 15, 0)
    services.registrar_fabricacion(db, prod.id, 100, None)
    # 30 vendidas en la ventana (hoy y 29 días atrás), 5 fuera de la ventana
    services.registrar_venta(db, canal="wa", items=[(prod.id, 20, None)], fecha=ahora)
    services.registrar_venta(db, canal="wa", items=[(prod.id, 10, None)], fecha=ahora - timedelta(days=29))
    services.registrar_venta(db, canal="wa", items=[(prod.id, 5, None)], fecha=ahora - timedelta(days=30))
    cancelada, _ = services.registrar_venta(db, canal="wa", items=[(prod.id, 7, None)], fecha=ahora)
    services.cancelar_venta(db, cancelada.id, None)

    ritmo = services.ventas_por_dia(db, ahora)
    assert ritmo[prod.id] == pytest.approx(30 / 30)
    # stock = 100 - 20 - 10 - 5 - 7 + 7 = 65 → 65 días de cobertura → verde
    stock = services.stock_actual(db, prod.id)[prod.id]
    assert stock == 65
    assert services.cobertura(stock, ritmo[prod.id]).clase == "st-verde"


def test_faltantes_avisa_si_se_vende_mas_de_lo_que_hay(db, prod):
    services.registrar_fabricacion(db, prod.id, 2, None)
    assert services.faltantes(db, [(prod.id, 2, None)]) == []
    (p, pedido, hay), = services.faltantes(db, [(prod.id, 3, None)])
    assert (p.id, pedido, hay) == (prod.id, 3, 2)


def test_seed_catalogo_real(db):
    assert db.query(Producto).count() == 29
    from app.seed import sembrar_base

    sembrar_base(db)  # idempotente
    assert db.query(Producto).count() == 29
    assert db.query(Producto).filter_by(sku="pro-240").one().precio_lista == 589000
