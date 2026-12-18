import pytest
from fastapi.testclient import TestClient
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.db import get_db, make_engine
from app.main import app
from app.models import Base, Producto
from app.seed import sembrar_base


@pytest.fixture()
def engine():
    eng = make_engine("sqlite://", poolclass=StaticPool)
    Base.metadata.create_all(eng)
    yield eng
    eng.dispose()


@pytest.fixture()
def db(engine):
    S = sessionmaker(bind=engine, expire_on_commit=False)
    with S() as s:
        sembrar_base(s)
        yield s


@pytest.fixture()
def prod(db):
    """Un producto del catálogo real (Panel LED Pro 240W)."""
    return db.query(Producto).filter_by(sku="pro-240").one()


@pytest.fixture()
def client(engine, db):
    S = sessionmaker(bind=engine, expire_on_commit=False)

    def _db():
        with S() as s:
            yield s

    app.dependency_overrides[get_db] = _db
    with TestClient(app, follow_redirects=False) as c:
        yield c
    app.dependency_overrides.clear()


def _csrf(client, url="/login"):
    import re

    html = client.get(url).text
    return re.search(r'name="csrf" value="([^"]+)"', html).group(1)


@pytest.fixture()
def login(client):
    def _login(email, password):
        r = client.post("/login", data={"email": email, "password": password, "csrf": _csrf(client)})
        assert r.status_code == 303, r.text
        return client

    return _login


@pytest.fixture()
def token(client):
    return lambda url="/": _csrf(client, url)
