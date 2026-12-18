"""La migración inicial crea lo mismo que el modelo, y los datos de ejemplo cierran."""
from datetime import datetime

from alembic import command
from alembic.config import Config as AlembicConfig
from sqlalchemy import inspect

from app import services
from app.db import make_engine
from app.models import Base, Venta
from app.seed import sembrar_base, sembrar_demo


def test_migracion_coincide_con_el_modelo(tmp_path):
    url = f"sqlite:///{tmp_path / 'm.db'}"
    cfg = AlembicConfig("alembic.ini")
    cfg.attributes["url"] = url
    command.upgrade(cfg, "head")
    insp = inspect(make_engine(url))
    tablas = set(insp.get_table_names()) - {"alembic_version"}
    assert tablas == set(Base.metadata.tables)
    for nombre, t in Base.metadata.tables.items():
        assert {c["name"] for c in insp.get_columns(nombre)} == {c.name for c in t.columns}, nombre
    assert {u["name"] for u in insp.get_unique_constraints("venta")} == {"uq_venta_canal_externo"}


def test_datos_de_ejemplo(db):
    assert sembrar_demo(db, datetime(2026, 12, 8, 18, 0)) is True
    assert sembrar_demo(db) is False  # no repite
    assert db.query(Venta).count() > 100
    stock = services.stock_actual(db)
    assert len(stock) == 29 and all(n >= 0 for n in stock.values())
    sembrar_base(db)
