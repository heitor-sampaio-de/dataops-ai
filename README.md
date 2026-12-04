# DataOps AI

DataOps AI is a local-first platform for investigating data pipeline failures. The
goal is to bring pipeline metadata, logs, SQL, repository context, and runbooks
into one workflow so operators can identify root causes and approve remediation.

Phase 1 provides a FastAPI service, Typer CLI, one-turn agent, typed tool
registry, PostgreSQL schema, and observability. The agent uses a structured
decision to select typed tools for live host and time questions. General
questions go to the model without calling a tool.

## Architecture

```mermaid
flowchart TD
    Client["Local CLI or browser"] --> API["FastAPI"]
    API --> Agent["DataOps agent"]
    Agent --> Provider["LLM provider interface"]
    Provider --> Ollama["Native Ollama"]
    API --> Tools["Typed tool registry"]
    Tools --> Builtins["System info and UTC time"]
    API --> DB["PostgreSQL in Docker Compose"]
    API --> Obs["JSON logs and Prometheus metrics"]
```

See [architecture](docs/architecture.md) for dependency boundaries, configuration,
and the approval design.

## Requirements and Apple Silicon setup

Use Python 3.12 or later, uv, Git, Docker Desktop with Compose v2, and a native
Ollama installation for chat. On Apple Silicon, keep Python and Ollama native and
run only PostgreSQL in Compose. The PostgreSQL container has a 512 MiB memory
limit. On a 16 GB Mac, start with a small model and run one interactive request
at a time.

Install missing development tools with Homebrew. Start Docker Desktop before
starting PostgreSQL.

```sh
brew install uv python@3.12
brew install --cask docker-desktop  # if Docker Desktop is missing
```

## Ollama setup

```sh
brew install ollama
make ollama-dev
```

In another terminal, choose an Ollama model and pull it, for example
`ollama pull qwen2.5:3b`. Set `DATAOPS_OLLAMA_MODEL` in `.env` to the installed
name and tag. The model remains optional at startup. Model-backed questions
return a configuration error until it is set. The default Ollama URL is
`http://localhost:11434`.

## Development setup

```sh
cd ~/projects/dataops-ai
make bootstrap
make infra-up
uv run --locked alembic upgrade 0006_memory_permissions
make dev
```

`make bootstrap` copies `.env.example` to `.env` on first run and installs locked
dependencies. To use an existing Python 3.12+ interpreter, pass
`make bootstrap PYTHON=/path/to/python3`.

PostgreSQL listens on `127.0.0.1:5432` by default. `make infra-down` stops Compose
and preserves the named volume. Set matching connection variables in `.env` before
initializing a new volume. PostgreSQL applies its initialization credentials only
when creating the database.

The API binds to `127.0.0.1:8000`. With authentication disabled, interactive API docs are at
[Swagger](http://127.0.0.1:8000/docs). Prometheus metrics are at
[`/metrics`](http://127.0.0.1:8000/metrics).

## Web UI and private access

Open [DataOps AI](http://127.0.0.1:8000/) for chat, conversation history,
system status, and registered tools. Browser sessions store completed turns in
PostgreSQL. Use `make serve` for unattended operation and follow the
[remote access guide](docs/remote-access.md) for Tailscale HTTPS, token
authentication, and a macOS LaunchAgent example.

`GET /v1/status` returns service and dependency status with safe runtime
metadata. The session API supports creating and listing conversations at
`/v1/chat/sessions`, reading one conversation at `/v1/chat/sessions/{id}`,
and posting a turn to `/v1/chat/sessions/{id}/messages`.

## CLI and API examples

```sh
uv run dataops health
uv run dataops info
uv run dataops tools
uv run dataops ask "Explain this DataOps environment"

curl -i http://127.0.0.1:8000/health
curl -i http://127.0.0.1:8000/ready
curl http://127.0.0.1:8000/v1/system/info
curl http://127.0.0.1:8000/v1/tools
curl http://127.0.0.1:8000/v1/agent/chat \
  -H 'Content-Type: application/json' \
  -d '{"message":"What can you tell me about this DataOps environment?"}'
```

`/health` reports process liveness. `/ready` reports database and provider
status independently and returns HTTP 503 when either dependency is degraded.
Every response includes an `X-Request-ID` header. Chat also returns the ID in
its JSON payload. Tool-backed responses list the executed tools and return
`model: null` when the agent renders the verified facts directly. Two basic
English diagnostics remain available when the model is unavailable.

## Synthetic Personal Data Lake

Phase 6.1–6.5 synthetic implementation is **COMPLETE**. RustFS is the selected
S3-compatible backend. The synthetic pipeline uses isolated PostgreSQL,
RustFS and native Airflow, with PyArrow Parquet and bounded DuckDB aggregates.
Follow the [synthetic pipeline procedure](docs/adr/phase-6-synthetic-pipeline.md)
to provision the test environment and run all four DAGs.

Apply `0007_lake_catalog` only to an isolated test database. The development
setup above uses the established application revision `0006_memory_permissions`.
The lake is disabled by default. Operational readiness is **NOT_READY**,
independent encrypted disaster recovery is **PENDING**, real personal data
ingestion is **NOT_AUTHORIZED**. Phase 6.6 synthetic mobile collector source is
implemented on `feat/phase-6.6-healthkit-collector`; it is not deployed to the
Mac Mini. See the [mobile health guide](docs/mobile-health.md).
See the [operational gates](docs/adr/phase-6-operational-gates.md).

## Tests

```sh
make test
make lint
make typecheck
make format
DATAOPS_TEST_POSTGRES=1 uv run pytest -m postgres
```

The default tests use local fixtures or mocked providers. Start PostgreSQL and
apply migrations before running the opt-in database test. See the
[development guide](docs/development.md) for configuration and commands.

## Security

See the [deployment security guide](docs/security.md) for authentication,
Tailscale access controls, diagnostics, and the threat model.

The default deployment uses loopback. Authentication and transport security are
prerequisites for exposing the API to other devices. The agent validates model
decisions against the read-only catalog and executes tools through the registry.
Tools accept typed arguments and the registry rejects
all write risks. Future write actions will require a human decision bound to the
proposed tool and exact arguments. System information is limited to hostname,
OS, architecture, and Python version. JSON logs omit prompts and answers.
Persistence of successful model-backed chats is opt-in via `DATAOPS_STORE_AGENT_RUNS`.

## Roadmap

Phase 1 is completed. See the [roadmap](docs/roadmap.md) for Phase 2 status and
the explicit authorization required to start each phase.

## DataOps Playground

Run `make playground-up` to provision the synthetic datasets and private Airflow
service. Restart the native API to load the generated viewer settings. See
[Playground](docs/playground.md) for DAGs, lifecycle commands, and sample queries.

See [Incident investigations](docs/investigations.md) for Phase 4 report workflows.
