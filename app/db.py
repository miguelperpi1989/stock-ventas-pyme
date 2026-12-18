from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from . import config


def make_engine(url: str = config.DATABASE_URL, **kw):
    if url.startswith("sqlite"):
        kw.setdefault("connect_args", {"check_same_thread": False})
    engine = create_engine(url, **kw)
    if url.startswith("sqlite"):

        @event.listens_for(engine, "connect")
        def _fk(dbapi_conn, _):  # SQLite no valida claves foráneas por defecto
            cur = dbapi_conn.cursor()
            cur.execute("PRAGMA foreign_keys=ON")
            cur.close()

    return engine


engine = make_engine()
SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()
