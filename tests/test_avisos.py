from datetime import timedelta

import pytest
from sqlalchemy.orm import sessionmaker

from app import avisos, config, services
from app.models import Config


class Falso:
    def __init__(self):
        self.enviados = []

    def enviar(self, asunto, cuerpo):
        self.enviados.append((asunto, cuerpo))


class Roto:
    def enviar(self, asunto, cuerpo):
        raise RuntimeError("sin red")


@pytest.fixture()
def sin_hook(monkeypatch):
    """Los tests de lógica llaman a revisar_rojos a mano; el hook automático se saca de en medio."""
    monkeypatch.setattr(services, "hooks_stock", [h for h in services.hooks_stock if h is not avisos._hook])


def _vender(db, prod, n, dias_atras=1):
    return services.registrar_venta(
        db, canal="local", items=[(prod.id, n, None)], usuario_id=None,
        fecha=config.ahora() - timedelta(days=dias_atras),
    )


def test_interfaz_notificador_y_consola(capsys):
    avisos.NotificadorConsola().enviar("Hola", "cuerpo")
    assert "Hola" in capsys.readouterr().out
    assert isinstance(avisos.notificador_actual(), avisos.NotificadorConsola)


def test_resumen_semanal_tiene_canales_top_y_reponer(db, prod, sin_hook):
    services.registrar_fabricacion(db, prod.id, 100, None)
    _vender(db, prod, 20)
    f = Falso()
    avisos.enviar_resumen_semanal(db, f)
    asunto, cuerpo = f.enviados[0]
    assert "resumen semanal" in asunto
    assert "VENTAS POR CANAL" in cuerpo and "TOP 5" in cuerpo and "QUÉ REPONER" in cuerpo
    assert prod.nombre in cuerpo


def _preparar_en_verde(db, prod):
    services.registrar_fabricacion(db, prod.id, 1000, None)
    _vender(db, prod, 30, dias_atras=2)  # ritmo 1/día
    db.commit()


def test_aviso_de_rojo_una_sola_vez(db, prod, sin_hook):
    _preparar_en_verde(db, prod)
    f = Falso()
    assert avisos.revisar_rojos(db, notificador=f) == []  # ~970 días: verde
    services.registrar_conteo(db, prod.id, 5, None)
    assert avisos.revisar_rojos(db, [prod.id], notificador=f) == [prod.nombre]
    assert len(f.enviados) == 1
    assert avisos.revisar_rojos(db, [prod.id], notificador=f) == []  # no repite
    # sale del rojo y vuelve a entrar: avisa de nuevo
    services.registrar_conteo(db, prod.id, 1000, None)
    avisos.revisar_rojos(db, [prod.id], notificador=f)
    services.registrar_conteo(db, prod.id, 3, None)
    assert avisos.revisar_rojos(db, [prod.id], notificador=f) == [prod.nombre]
    assert len(f.enviados) == 2


def test_si_el_envio_falla_se_reintenta(db, prod, sin_hook):
    _preparar_en_verde(db, prod)
    avisos.revisar_rojos(db, notificador=Falso())
    services.registrar_conteo(db, prod.id, 5, None)
    with pytest.raises(RuntimeError):
        avisos.revisar_rojos(db, [prod.id], notificador=Roto())
    f = Falso()
    assert avisos.revisar_rojos(db, [prod.id], notificador=f) == [prod.nombre]


def test_hook_de_stock_avisa_por_consola(db, prod, capsys):
    assert avisos._hook in services.hooks_stock
    _preparar_en_verde(db, prod)
    avisos.revisar_rojos(db)  # línea de base
    capsys.readouterr()
    services.registrar_conteo(db, prod.id, 4, None)  # dispara el hook
    assert "en rojo" in capsys.readouterr().out
    assert db.get(Config, avisos.CLAVE_ROJOS) is not None


def test_cli(engine, db, capsys, monkeypatch, sin_hook):
    import app.db as appdb

    monkeypatch.setattr(appdb, "SessionLocal", sessionmaker(bind=engine, expire_on_commit=False))
    assert avisos.main(["semanal"]) == 0
    assert "resumen semanal" in capsys.readouterr().out
    assert avisos.main(["nada"]) == 2
