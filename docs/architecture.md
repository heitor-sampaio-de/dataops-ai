# Architecture

DataOps AI runs as a modular monolith. The API owns the lifespan of a shared
HTTP client and a small async PostgreSQL pool. The CLI is an HTTP client so it
can target another API address later. The process starts without contacting
Ollama or PostgreSQL and probes each when readiness is requested.

## Boundaries

- The agent depends on an async LLM protocol and exchanges typed messages and
  responses. The composition root selects the Ollama adapter. New providers can
  supply their own chat and readiness implementations.
- A provider-neutral planner uses a structured decision and schemas from the
  read-only tool catalog. The agent validates the entire plan and executes at
  most three distinct calls through the registry. Simple factual replies render
  tool evidence directly. Mixed questions pass evidence to a separate model
  generation and display verified facts alongside the explanation.
- The tool registry validates arguments through each tool's Pydantic model and
  rejects every non-read-only invocation before handing off to the tool.
- Approval models record the proposed tool, arguments, risk, and status.
  The approval service protocol defines submission and a human decision.
  Future execution must verify reviewer identity and bind a single-use approval
  to the exact request, tool, and arguments at execution time.
- SQLAlchemy owns database access. Alembic owns schema changes. The foundation
  revision creates agent runs, incidents, and approval requests. Prompt and
  answer storage defaults to off. With storage enabled, a successful
  model-backed response requires the database transaction to commit.
- Each HTTP request has a generated UUID carried by a context variable, logs,
  and the response header. Prometheus tracks agent, provider, and tool activity
  using bounded labels. The HTTP boundary is the attachment point for later
  OpenTelemetry instrumentation.

## Deployment

Run the API and Ollama natively on Apple Silicon and PostgreSQL in Compose.
The API remains an ordinary ASGI app and selects network dependencies through
environment configuration. A future container or Kubernetes deployment can
supply external PostgreSQL and LLM endpoints and use separate liveness and
readiness probes. Add authentication and TLS before enabling remote access.

## Web access and conversation history

FastAPI serves same-origin HTML, CSS, and JavaScript. A bearer-token check
protects API operations, documentation, and metrics when enabled. The static
UI can load before authentication and fetches data only after authorization.
The app defaults to loopback. Tailscale Serve can terminate HTTPS in front of
the loopback app. PostgreSQL and Ollama keep local addresses.

Session routes reuse the existing agent. The service saves each completed user
and assistant pair in one database transaction with the assistant's model,
latency, and executed tool names. Concurrent turns serialize their writes
within a session. The planner and generator receive up to six recent messages
from the current session, with each message capped at 1,000 characters. History resolves
references and carries no authority over current runtime facts.
The token grants access to the entire instance, including all chat history.

Each turn associates its request ID with a chat session ID and a preallocated
assistant message ID. Tool and LLM events use the same correlation context.
Application logs omit credentials, prompts, responses, and tool results.

### Runtime target and capability routing

The model proposes a route in structured output. A proposed local tool call
must pass a separate semantic target check before it can become an executable
plan. Only `SELF_RUNTIME` is eligible. General replies skip the second call.
Both stages use the current turn and bounded history, so a subject change can
override an earlier host target. The registry describes each capability's
scope, exposed facts, argument schema, and risk. Capability and unavailable
responses can be rendered directly from application policy, and eligible tools
still pass the registry's argument and risk gates.

Planning latency includes the conditional target check, which is also recorded
separately. Evaluation reports include the resolved target, accepted decision,
and observed tool calls. Logs omit prompts and reasoning.

## DataOps Playground

A single private Airflow container uses LocalExecutor and a dedicated metadata
database on the existing PostgreSQL instance. DAG tasks write synthetic data in
a second isolated database. Agent tools access Airflow through its Viewer role
and PostgreSQL through a separate catalog reader. The existing authenticated
API serves chat and the Playground view. See [Playground](playground.md).

## Incident Memory

The investigation engine retrieves bounded historical context once it has
direct failure evidence for the current run. Its final classification remains
grounded in current evidence. Two application PostgreSQL tables persist
versioned signatures and distinct executions through a restricted database role.
The existing web application exposes an incident timeline and on-demand
evidence. See [Incident Memory](incident-memory.md).

## Synthetic mobile health collection

The Phase 6.6 iOS app uses protocol-isolated synthetic and HealthKit providers,
an actor-owned SQLite queue, Keychain device credentials, and an authenticated
FastAPI adapter. PostgreSQL acknowledges a batch only after the acceptance
transaction commits. A separate mobile lake adapter preserves typed quantity,
sleep, workout, and deletion records instead of changing the Phase 6.1–6.5
integer schema. Bronze/Silver publication remains manifest-based; Gold is a
current-state snapshot so tombstones remove deleted logical records. See
[Mobile health](mobile-health.md) and
[ADR 0002](adr/0002-phase-6.6-mobile-health.md).
