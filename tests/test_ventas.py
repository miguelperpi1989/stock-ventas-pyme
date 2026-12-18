"""Idempotencia y cancelación."""
import pytest
from sqlalchemy.exc import IntegrityError

from app import services
from app.models import StockMov, Venta


def test_orden_externa_repetida_no_duplica_nada(db, prod):
    services.registrar_fabricacion(db, prod.id, 10, None)
    v1, creada1 = services.registrar_venta(db, canal="ml", externo_id="ML-123", items=[(prod.id, 2, None)])
    v2, creada2 = services.registrar_venta(db, canal="ml", externo_id="ML-123", items=[(prod.id, 2, None)])
    assert creada1 and not creada2
    assert v1.id == v2.id
    assert db.query(Venta).count() == 1
    assert services.stock_actual(db, prod.id)[prod.id] == 8  # bajó una sola vez


def test_mismo_id_externo_en_otro_canal_es_otra_venta(db, prod):
    services.registrar_fabricacion(db, prod.id, 10, None)
    services.registrar_venta(db, canal="ml", externo_id="123", items=[(prod.id, 1, None)])
    _, creada = services.registrar_venta(db, canal="web", externo_id="123", items=[(prod.id, 1, None)])
    assert creada
    assert services.stock_actual(db, prod.id)[prod.id] == 8


def test_la_base_rechaza_duplicados_aunque_falle_la_logica(db, prod):
    db.add(Venta(fecha=__import__("datetime").datetime(2026, 1, 1), canal="ml", externo_id="X", total=0))
    db.commit()
    db.add(Venta(fecha=__import__("datetime").datetime(2026, 1, 1), canal="ml", externo_id="X", total=0))
    with pytest.raises(IntegrityError):
        db.commit()
    db.rollback()


def test_ventas_manuales_sin_id_externo_no_chocan(db, prod):
    services.registrar_fabricacion(db, prod.id, 10, None)
    for _ in range(3):
        _, creada = services.registrar_venta(db, canal="wa", items=[(prod.id, 1, None)])
        assert creada
    assert db.query(Venta).count() == 3


def test_cancelar_devuelve_el_stock_sin_borrar_nada(db, prod):
    services.registrar_fabricacion(db, prod.id, 10, None)
    v, _ = services.registrar_venta(db, canal="local", items=[(prod.id, 4, 600000)])
    assert v.total == 2400000
    assert services.stock_actual(db, prod.id)[prod.id] == 6

    assert services.cancelar_venta(db, v.id, None) is True
    db.refresh(v)
    assert v.estado == "cancelada"
    assert services.stock_actual(db, prod.id)[prod.id] == 10
    # nada se borra: quedan el movimiento de venta y el inverso
    movs = db.query(StockMov).filter_by(ref_venta_id=v.id).order_by(StockMov.id).all()
    assert [(m.tipo, m.cantidad) for m in movs] == [("venta", -4), ("devolucion", 4)]
    assert db.query(Venta).count() == 1 and len(v.items) == 1


def test_cancelar_dos_veces_no_devuelve_dos_veces(db, prod):
    services.registrar_fabricacion(db, prod.id, 10, None)
    v, _ = services.registrar_venta(db, canal="wa", items=[(prod.id, 4, None)])
    assert services.cancelar_venta(db, v.id, None) is True
    assert services.cancelar_venta(db, v.id, None) is False
    assert services.stock_actual(db, prod.id)[prod.id] == 10


def test_cancelar_venta_inexistente(db):
    with pytest.raises(services.ErrorNegocio):
        services.cancelar_venta(db, 999, None)


def test_precio_por_defecto_es_el_de_lista(db, prod):
    v, _ = services.registrar_venta(db, canal="wa", items=[(prod.id, 2, None)])
    assert v.items[0].precio_unit == prod.precio_lista == 589000
    assert v.total == 2 * 589000
