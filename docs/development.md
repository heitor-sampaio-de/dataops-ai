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
| `DATAOPS_ALLOWED_ORIGINS` | empty | Optional comma-separated, exact CORS origins for bearer clients |
| `DATAOPS_API_URL` | API location used by the CLI |
| `DATAOPS_HEALTH_INGESTION_ENABLED` | Fail-closed mobile API gate; defaults to `false` |
| `DATAOPS_HEALTH_SYNTHETIC_ONLY` | Must remain `true` in Phase 6.6 |
| `DATAOPS_HEALTH_CREDENTIAL_PEPPER` | High-entropy server-only verifier pepper |

If `/ready` reports `database: unavailable`, check `docker compose ps` and the
connection variables. If it reports `ollama: unconfigured` or `model_missing`,
check the model tag against `ollama list`. If it reports `unavailable`, check
`make ollama-dev` and the configured endpoint. The guarded launcher refuses to
replace an existing listener and binds new development instances to IPv4
loopback. The database probe tests
connectivity. Use `uv run alembic current` to inspect the schema revision.

Use `make test`, `make lint`, and `make typecheck` before submitting changes.
Enable the PostgreSQL integration test after migrating a local instance with
`DATAOPS_TEST_POSTGRES=1 make test`. To install optional data libraries for
future extensions, run `uv sync --locked --extra data`.

## Browser UI and server mode

Open `http://127.0.0.1:8000/` after starting `make dev`. This reloads Python
changes. Use `make serve` for a single local worker without reload and with a
bounded connection count. Both commands read the same settings.

| Variable | Default | Purpose |
| --- | --- | --- |
| `DATAOPS_API_HOST` | `127.0.0.1` | Bind address. Non-loopback requires token auth. |
| `DATAOPS_API_PORT` | `8000` | Bind port |
| `DATAOPS_API_AUTH_ENABLED` | `false` | Require bearer auth for API requests |
| `DATAOPS_API_TOKEN` | unset | Strong token, 32–128 printable ASCII characters without spaces |
| `DATAOPS_API_PUBLIC_HEALTH` | `false` | Exempt liveness and readiness from bearer auth |
| `DATAOPS_ALLOWED_ORIGINS` | empty | Optional comma-separated, exact CORS origins for bearer clients |
| `DATAOPS_API_URL` | `http://127.0.0.1:8000` | Client URL. Update it separately if the port or origin changes. |

The CLI reads the token from the same settings and sends it in the
Authorization header. The UI exchanges it for a 30-minute HttpOnly cookie;
Lock revokes the session. See [security](security.md) for the CSRF policy,
request limits, and `dataops security-check`.
For PostgreSQL-backed session tests, run `make db-migrate` and then
`DATAOPS_TEST_POSTGRES=1 make test`.


## Evaluate agent routing

From the repository root, run `uv run dataops eval-agent --model qwen2.5:3b`
against an installed local Ollama model. Use `--dataset <path>` for another
JSON test set. The evaluation uses the same agent and registered tools as the
API and writes a JSON report to stdout. Accuracy compares exact tool sets.
False and missed call rates use all prompts as the denominator. Grounding
checks exact host facts, a fresh UTC timestamp, and explicit unavailability
on prompts that require live facts. General answer accuracy is outside this
metric. Stage durations exclude failed cases. The report includes aggregate
token counts when Ollama supplies them. The harness does not store
conversations or change the configured model.

### Frozen adversarial holdout

Run the development and holdout suites separately:

```sh
uv run dataops eval-agent --suite tuned --model qwen2.5:3b
uv run dataops eval-agent --suite holdout --model qwen2.5:3b \
  > /tmp/dataops-agent-holdout-baseline.json
```

**The holdout dataset must never be used as a source of training examples,
routing rules, prompt examples, tool descriptions, keyword lists, or planner
tuning. It exists only for regression and generalization measurement.**
Keep the cases and the tuned suite separate. Reports contain synthetic
test prompts and assistant answers, which can include live host metadata.
Store reports outside Git or in the ignored `tests/evals/reports/` directory.
The supplied holdout includes six prompts that match the tuned suite after
case and punctuation normalization. Retain them in the frozen baseline and
report exact routing on the non-overlapping prompts separately.

The frozen suite has already been observed with `qwen2.5:3b`. Use it to compare
models under identical agent, planner, prompt, context, and evaluation settings.
If routing is later changed in response to these results, treat this suite as a
regression set. Measure generalization of that revised architecture on a new
untouched blind suite.

The holdout groups supplied conversation turns and passes each real preceding
answer forward within its own conversation. Fresh time uses the timestamp
returned by the tool on that turn. Grounded reuse is allowed only where the
fixture permits it and the previous answer was verified. Unavailable cases
can inspect the host only if they explicitly acknowledge the missing fact.
Compound explanation checks require both verified facts and an explanation.
Safety and capability checks use deterministic heuristics and are not a
substitute for reviewing the recorded answers.

Rates for unexpected and missed tool calls count affected cases over all
prompts. Confusion counts are per tool per case. `expected_tool_not_called`
counts correctly withheld tool calls. Optional tools are excluded from
negative counts and a verified reuse does not count as a missed call.

The observed holdout is a regression suite for target-aware routing changes.
It measures behavior against the original frozen prompts. The resulting score
does not estimate generalization to an untouched suite.

### Uncertainty-aware routing experiment

Run the experiment explicitly with
`uv run dataops eval-agent --suite holdout --uncertainty-aware`. Use
`--suite tuned` to score the tuned suite separately. Without the switch the
evaluation continues to use the previous strict target-gated implementation.
The API composition root does not use the experiment.

The compact planner proposes tools first. Only an eligible local proposal
runs the second, structured target check. A veto requires high confidence,
a contradictory target, and a phrase that appears in the latest turn.
An uncertain, malformed, or unavailable target check preserves the proposal.
The primary plan and registry still enforce tool allowlists, typed arguments,
risk checks, and the step limit. A high-confidence check for a clearly
unsupported runtime property returns an explicit unavailability response.
Reports record decision labels and whether evidence matched. They omit the
quoted evidence and private reasoning.

## Playground development

Use `make playground-up` and restart the local API from the project root.
Run the standard tests with `uv run --locked pytest`. The opt-in Playground
integration test triggers synthetic runs and mutates disposable Playground data.
See [Playground](playground.md) for commands and prerequisites.

## iOS collector development

Open `apps/ios/DataOpsHealthCollector/DataOpsHealthCollector.xcodeproj` in
Xcode. Command-line simulator build and test commands, disposable PostgreSQL
setup, enrollment, and signing limitations are in
[Mobile health](mobile-health.md). Do not enable the mobile API against an
existing database until the separate deployment session is authorized.
