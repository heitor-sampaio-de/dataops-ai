# Roadmap

## Phase authorization

**Phase 6.7-A local read-only discovery, Phase 6.7-B.1 synthetic integration,
and Phase 6.7-B.2 isolated mobile security are authorized.** Phase 6.7-B.3
and real personal-data ingestion require separate authorization.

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
- Phase 6.7-B.1 — [synthetic mobile/backend integration](phase-6.7-b1-mobile-integration.md).
- Phase 6.7-B.2 — [scoped mobile security qualification](phase-6.7-b2-mobile-security.md).
- Phase 6.7-B.3 — **NOT_STARTED**.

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

## Phase 6.6-C — Cloudflare R2 candidate storage

- Isolated synthetic qualification: **PASS**. Worker selection is explicit.
- R2 is the candidate primary backend. RustFS remains the current default and
  is retained as the secondary local backend.
- Production deployment and real ingestion remain out of scope. Credential
  rotation is mandatory before production.
- See the [Cloudflare R2 ADR](adr/0004-phase-6.6-c-cloudflare-r2.md) for
  qualification procedures, access limits and rollback.

## Phase 6.6 mobile health collector

The native SwiftUI application, synthetic provider, durable queue, device API,
typed mobile lake adapter, and isolated migration are described in
[Mobile health](mobile-health.md). Real HealthKit collection is fail-closed.

## Phase 6.6-R and combined qualification

The resilience source checkpoint is published on the dedicated
`codex/phase-6.6-r-checkpoint` branch. Cold-boot qualification remains pending. Independent encrypted
disaster recovery is **BLOCKED** pending provisioning of a separate encrypted
destination and a full PostgreSQL and object restore drill. Operational
readiness is **NOT_READY**.

Mobile, resilience, and R2 passed scoped synthetic qualification in isolation
through 100,000 mobile records. The
[combined qualification ADR](adr/0005-phase-6.6-integrated-qualification.md)
records provider boundaries, the synthetic procedure, and remaining gates.

## Phase 6.7-B.1 — Synthetic HALO backend

Scoped backend qualification passed on disposable PostgreSQL, isolated
Airflow, private R2 and disposable RustFS. See the
[HALO backend qualification](phase-6.7-b1-halo-backend.md) for contracts,
aggregation rules, benchmark results and rollback boundaries.

Operational readiness remains **NOT_READY**. Independent encrypted disaster
recovery remains **BLOCKED**. Phase 6.7-B.2 is **NOT_STARTED**.

## Phase 6.7-B.2 — Backend security and DR

Synthetic encryption, key rotation, storage authorization and failure
handling are tracked in the [security and recovery qualification](phase-6.7-b2-security-dr.md).
The independent AWS backup stack remains a proposal. R2 rotation, production
permission qualification, independent restore and cold boot remain open.
Operational readiness is **NOT_READY**. Phase 6.7-B.3 is **NOT_STARTED**.

## Phase 6.7-B.2.1 — Independent AWS DR storage

The dedicated AWS backup stack passed synthetic single-object storage and
restore qualification. The full independent PostgreSQL and lake restore
drill remains pending. See the [AWS DR runbook](phase-6.7-b2-aws-dr.md).
Operational readiness remains **NOT_READY**. Phase 6.7-B.3 is **NOT_STARTED**.

## Phase 6.7-B.2.2 — Automated independent backup

The manual-only backup DAG and independent KMS recovery were qualified on
synthetic data. See the [independent backup runbook](phase-6.7-b2-independent-pipeline.md)
for benchmark evidence, exact-version inventories and remaining limitations.
The full isolated restore is still pending. Operational readiness is
**NOT_READY**. Phase 6.7-B.3 is **NOT_STARTED**.

## Phase 6.7-B.2.3 and B.2.4 — Independent disaster recovery

Synthetic qualification complete. AWS exact-version restore and medallion
reconciliation passed at 1,000, 10,000 and 100,000 records. A separate timed
exercise recovered confirmed Incident Memory history and measured RPO and RTO.
See [the recovery runbook and measured evidence](phase-6.7-b2-full-disaster-recovery.md).
Operational readiness remains NOT_READY.

## Phase 6.7-B.2.5 — Operational qualification

The isolated candidate integrates the approved backend and mobile checkpoints.
See the [operational qualification runbook](phase-6.7-b25-operational-qualification.md)
for open gates and the physical iPhone handoff. Operational readiness is NOT_READY.

### Phase 6.7-B.2.5 — AWS primary qualification path

AWS S3 is the candidate primary provider for synthetic operational qualification.
RustFS remains supported locally. R2 is optional, and its exposed-credential
revocation remains a separate consumer-reviewed task. See the
[AWS primary qualification runbook](phase-6.7-b25-aws-primary.md). Production
readiness remains NOT_READY.
