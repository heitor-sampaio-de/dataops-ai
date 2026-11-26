UV ?= uv
PYTHON ?= 3.12
.PHONY: bootstrap dev serve test lint typecheck format infra-up infra-down db-migrate health

bootstrap:
	test -f .env || cp .env.example .env
	$(UV) sync --locked --python $(PYTHON)

dev:
	$(UV) run --locked python -m apps.api.server --dev

serve:
	$(UV) run --locked python -m apps.api.server

test:
	$(UV) run --locked pytest

lint:
	$(UV) run --locked ruff check .

typecheck:
	$(UV) run --locked mypy .

format:
	$(UV) run --locked ruff format .

infra-up:
	docker compose up -d --build --wait postgres

infra-down:
	docker compose down

db-migrate:
	$(UV) run --locked alembic upgrade head

health:
	$(UV) run --locked dataops health
