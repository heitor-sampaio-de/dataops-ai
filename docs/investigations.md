# Incident investigations

Phase 4 adds a bounded read-only investigator to the existing API. In chat,
ask “Why did orders_daily fail?” or specify a run with
`run_id: <id>`. The Investigations tab displays stored reports. When a
conversation has a report, questions about its failed task, evidence, changes,
or recommended action can use that report without running tools again.

The API supports `POST /v1/investigations`, `GET /v1/investigations`,
`GET /v1/investigations/{id}`, and `GET /v1/investigations/{id}/evidence`.
Create a report with a `query` and optionally `dag_id`, `run_id`, and the
UUID of an existing `incident_id`. The existing bearer or browser session
authorization applies. Apply the Alembic migration before running the updated
API.

The investigator pins subsequent task and log requests to the observed run
ID. Registered read-only tools validate arguments and apply their usual risk
gate. A constrained semantic choice selects metadata inspection within a
fixed relation map. Classification uses sanitized exception signals, and
confidence depends on corroborating evidence. A schema that changed between
the failed run and the investigation can prevent confirming the cause.
Reports distinguish observed evidence, inferred explanations, and advice.

The API stores structured reports in the application database. Airflow and the
Playground remain read-only from the investigator. Reports store bounded
evidence summaries and identifiers. They contain neither hidden reasoning nor
complete logs. Limits can be set through the `DATAOPS_INVESTIGATION_MAX_STEPS`,
`DATAOPS_INVESTIGATION_MAX_EVIDENCE`,
`DATAOPS_INVESTIGATION_MAX_EVIDENCE_BYTES`, and
`DATAOPS_INVESTIGATION_MAX_LOG_BYTES` settings.

## Live evaluation

An operator can prepare synthetic failures with the existing Playground
controls. Trigger one synthetic run per case in
`tests/integration/test_investigations_live.py` using
`phase4-<case-slug>-<unique-id>`. Stage clean orders before preparing sales
failures. Clear each switch after its run, except for schema drift. Prepare
schema drift last and keep it active until the acceptance suite finishes so
the database observation can be compared with the latest failed run. Then
clear the switch. Execute the
suite with `DATAOPS_TEST_INVESTIGATIONS=1 uv run --locked pytest -s
tests/integration/test_investigations_live.py`. The suite reads known runs
and scores structured outcomes, tool coverage, and latency. Its unsupported
claim metric covers run and task fields. Its run check verifies the selected
run ID rather than measuring latest-run discovery.


Chat returns a bilingual summary based on structured observations. Investigation
messages include an optional `investigation` object with the status, cause,
confidence, evidence summary, and report ID. The browser opens bounded evidence
on demand. Tool payload summaries appear only in the nested technical details.
Older chat messages remain as originally stored.
