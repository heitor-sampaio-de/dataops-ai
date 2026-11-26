# Architecture

DataOps AI runs as a modular monolith. The API owns the lifespan of a shared
HTTP client and a small async PostgreSQL pool. The CLI is an HTTP client so it
can target another API address later. The process starts without contacting
Ollama or PostgreSQL and probes each when readiness is requested.

## Boundaries

- The agent depends on an async LLM protocol and exchanges typed messages and
  responses. The composition root selects the Ollama adapter. New providers can
  supply their own chat and readiness implementations.
- The agent recognizes host-information and current-time questions, calls the
  registered tools, and formats verified results directly. Other questions go
  to a single model request with a system message describing the deployed scope.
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
within a session. History is for display and is not replayed into the model.
The token grants access to the entire instance, including all chat history.

Each turn associates its request ID with a chat session ID and a preallocated
assistant message ID. Tool and LLM events use the same correlation context.
Application logs omit credentials, prompts, responses, and tool results.
