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
	$(UV) run --locked python -m apps.cli.development_network compose
	docker compose up -d --build --wait postgres
	$(UV) run --locked python -m apps.cli.development_network compose-verify postgres

infra-down:
	docker compose down

db-migrate:
	$(UV) run --locked alembic upgrade head

health:
	$(UV) run --locked dataops health

PLAYGROUND_COMPOSE_ARGS = --env-file .env --env-file .env.playground-operator -f docker-compose.yml -f docker-compose.playground.yml
PLAYGROUND_COMPOSE = docker compose $(PLAYGROUND_COMPOSE_ARGS)
.PHONY: playground-up playground-down playground-reset ollama-dev

ollama-dev:
	$(UV) run --locked python -m apps.cli.development_network ollama

playground-up: infra-up
	$(UV) run --locked dataops playground setup
	$(UV) run --locked python -m apps.cli.development_network compose $(PLAYGROUND_COMPOSE_ARGS)
	$(PLAYGROUND_COMPOSE) up -d --no-deps airflow
	$(UV) run --locked python -m apps.cli.development_network compose-verify airflow $(PLAYGROUND_COMPOSE_ARGS)

playground-down:
	$(PLAYGROUND_COMPOSE) stop airflow

playground-reset:
	$(UV) run --locked dataops playground reset
