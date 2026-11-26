UV ?= uv
PYTHON ?= 3.12
.PHONY: bootstrap dev test lint typecheck format infra-up infra-down db-migrate health

bootstrap:
	test -f .env || cp .env.example .env
	$(UV) sync --locked --python $(PYTHON)

dev:
	$(UV) run --locked uvicorn apps.api.main:app --host 127.0.0.1 --port 8000 --no-access-log

test:
	$(UV) run --locked pytest

lint:
	$(UV) run --locked ruff check .

typecheck:
	$(UV) run --locked mypy .

format:
	$(UV) run --locked ruff format .

infra-up:
	docker compose up -d --wait postgres

infra-down:
	docker compose down

db-migrate:
	$(UV) run --locked alembic upgrade head

health:
	$(UV) run --locked dataops health
