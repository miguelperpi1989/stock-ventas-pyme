#!/bin/sh
# Levanta Brote en http://localhost:8000 con datos de ejemplo (usa .venv).
set -e
cd "$(dirname "$0")"
.venv/bin/alembic upgrade head
.venv/bin/python -m app.seed --demo
exec .venv/bin/uvicorn app.main:app --reload --host 127.0.0.1 --port "${PORT:-8000}"
