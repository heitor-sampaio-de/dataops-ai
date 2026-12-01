# Roadmap

## Phase authorization

**Current authorized scope is Phase 5 only.** Start Phase 6 only after the
user explicitly authorizes Phase 6.

- Before making changes, verify that the requested work belongs to the currently
  authorized phase.
- Never start, partially implement, scaffold, or prepare implementation work for
  a new phase unless the user explicitly authorizes that specific phase.
- Completing the current phase does not authorize the next phase. Never infer
  authorization from the roadmap, previous prompts, or next recommended steps.
- Record any improvements or future work outside the authorized phase only under
  **Next recommended steps**. Leave that work unimplemented.
- If a request crosses phase boundaries, implement only the portion within the
  authorized phase and report the remaining work.

## Current status

- Phase 1: Complete
- Phase 2: Functional implementation complete. Existing residual security
  findings remain tracked separately. See [Security](security.md).
- Agent Intelligence Refinement: Complete
- Phase 3: Complete
- Phase 4: Complete
- Phase 5: Complete
- Phase 6: Not started

## Planned phases

| Phase | Scope |
| --- | --- |
| 1 | Foundation with a native API and CLI, provider abstraction, typed tools, PostgreSQL, and metrics |
| 2 | Trusted remote access with Tailscale and a simple mobile-friendly web UI |
| 3 | DataOps Playground with PostgreSQL, Airflow, sample pipelines, and controlled failures |
| 4 | Investigation agent with log, Git, read-only SQL, metadata, and pipeline relationship tools |
| 5 | Incident Memory and Knowledge Layer |
| 6 | Incident intelligence with incident history, similarity, and root-cause analysis |
| 7 | Knowledge and retrieval layer for runbooks, schemas, repositories, and documentation |
| 8 | Human-approved remediation for backfills, retries, and controlled changes |
| 9 | Production observability, alerting, and dashboards |

## Phase 3 Playground

The local Playground runs four synthetic commerce pipelines in Airflow. See
[Playground](playground.md) for setup, failure controls, and acceptance evidence.

## Phase 4 investigations

See [Incident investigations](investigations.md) for the API, evidence limits,
and the controlled evaluation suite.

## Phase 5 incident memory

See [Incident Memory](incident-memory.md) for the schema, security boundary,
evaluation, and rollback procedure.
