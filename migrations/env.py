from logging.config import fileConfig

from alembic import context

from app import config as app_config
from app.db import make_engine
from app.models import Base

cfg = context.config
if cfg.config_file_name:
    fileConfig(cfg.config_file_name)
target_metadata = Base.metadata


def _url() -> str:
    return cfg.attributes.get("url") or app_config.DATABASE_URL


def run_migrations_offline() -> None:
    context.configure(url=_url(), target_metadata=target_metadata, literal_binds=True, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = make_engine(_url())
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=target_metadata, render_as_batch=True)
        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
