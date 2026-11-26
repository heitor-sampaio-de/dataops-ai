# Development

Run `make bootstrap` from the repository root. The application loads `.env`
from the working directory and process environment variables take precedence.
Docker Compose uses the same PostgreSQL variable names. Use `make infra-up`
to wait for PostgreSQL, then `make db-migrate` to apply the schema.

| Variable | Purpose |
| --- | --- |
| `DATAOPS_LLM_PROVIDER` | Provider adapter, currently `ollama` |
| `DATAOPS_OLLAMA_URL` | Native Ollama endpoint |
| `DATAOPS_OLLAMA_MODEL` | An installed model name and optional tag |
| `DATAOPS_LLM_TIMEOUT_SECONDS` | Overall generation deadline |
| `DATAOPS_DB_HOST`, `DATAOPS_DB_PORT` | PostgreSQL endpoint |
| `DATAOPS_DB_NAME`, `DATAOPS_DB_USER`, `DATAOPS_DB_PASSWORD` | Database and credentials |
| `DATAOPS_STORE_AGENT_RUNS` | Explicitly opt in to storing successful prompts and answers |
| `DATAOPS_API_URL` | API location used by the CLI |

If `/ready` reports `database: unavailable`, check `docker compose ps` and the
connection variables. If it reports `ollama: unconfigured` or `model_missing`,
check the model tag against `ollama list`. If it reports `unavailable`, check
`ollama serve` and the configured endpoint. The database probe tests
connectivity. Use `uv run alembic current` to inspect the schema revision.

Use `make test`, `make lint`, and `make typecheck` before submitting changes.
Enable the PostgreSQL integration test after migrating a local instance with
`DATAOPS_TEST_POSTGRES=1 make test`. To install optional data libraries for
future extensions, run `uv sync --locked --extra data`.
