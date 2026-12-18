dev:
	sh correr.sh

test:
	.venv/bin/pytest -q

migrar:
	.venv/bin/alembic upgrade head

.PHONY: dev test migrar
