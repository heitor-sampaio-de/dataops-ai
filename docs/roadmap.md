# Roadmap

## Phase authorization

**Phase 6.7-A is authorized for local, read-only iPhone discovery and synthetic
qualification.** Phase 6.7-B and real personal-data ingestion require separate
authorization.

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
- Phase 6.1–6.5 synthetic implementation — **COMPLETE**
- Operational readiness — **NOT_READY**
- Independent encrypted disaster recovery — **PENDING**
- Real personal data ingestion — **NOT_AUTHORIZED**
- Phase 6.6 synthetic implementation — **SOURCE_IMPLEMENTED**; simulator and
  isolated backend validation are tracked in [Mobile health](mobile-health.md)
- Phase 6.7-A — scoped checkpoint covers six observed HALO HealthKit types and
  incremental heart-rate extraction on the physical iPhone. Full inventory
  classification, incremental extraction for the other types, and live
  deletion handling remain pending. See the
  [Discovery implementation and evidence](phase-6.7-a-healthkit-discovery.md).
- Phase 6.7-B — **NOT_AUTHORIZED**. See [Next recommended steps](#next-recommended-steps).

## Planned phases

| Phase | Scope |
| --- | --- |
| 1 | Foundation with a native API and CLI, provider abstraction, typed tools, PostgreSQL, and metrics |
| 2 | Trusted remote access with Tailscale and a simple mobile-friendly web UI |
| 3 | DataOps Playground with PostgreSQL, Airflow, sample pipelines, and controlled failures |
| 4 | Investigation agent with log, Git, read-only SQL, metadata, and pipeline relationship tools |
| 5 | Incident Memory and Knowledge Layer |
| 6 | Personal Data Lake foundation with provider-neutral S3 storage |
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

## Phase 6 storage qualification

See the [object storage ADR](adr/0001-phase-6-object-storage.md) for the
selected RustFS backend and its qualification. See the
[synthetic execution procedure](adr/phase-6-synthetic-pipeline.md) for
migration, acceptance results and opt-in test coverage.

## Phase 6.6 mobile health collector

The native SwiftUI application, synthetic provider, durable queue, device API,
typed mobile lake adapter, and isolated migration are described in
[Mobile health](mobile-health.md). Real HealthKit collection is fail-closed.

## Next recommended steps

### Proposed Phase 6.7-B

Seek separate approval for device-to-backend synthetic qualification. Reuse the
existing authenticated private FastAPI endpoint over Tailscale and the versioned
canonical ingestion contract. Qualify identical synthetic replays against each
approved backend while keeping object storage credentials and negotiation on the
server. Compare idempotency, deletion propagation, catalog checksums and queue
recovery after interruption. Leave native background upload deferred until its
delivery and cancellation behavior can be verified on a physical device. Real
health-data transmission needs separate authorization.
