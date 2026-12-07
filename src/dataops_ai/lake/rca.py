"""Deterministic RCA for trusted synthetic catalog evidence."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from dataops_ai.investigations.models import (
    Evidence,
    Hypothesis,
    InvestigationResult,
    LakeDag,
)
from dataops_ai.lake.tools import LakeEvidence

STORAGE_CODES = frozenset(
    {
        "volume_identity_unconfigured",
        "volume_unavailable",
        "mount_mismatch",
        "volume_identity_mismatch",
        "unsupported_volume",
        "encryption_not_verified",
        "storage_path_mismatch",
        "storage_permissions_invalid",
        "storage_path_unavailable",
        "filesystem_unavailable",
        "capacity_critical",
        "R2_UNAVAILABLE",
        "R2_CIRCUIT_OPEN",
        "R2_ACCESS_DENIED",
        "R2_OBJECT_UNAVAILABLE",
    }
)


def report(dag: LakeDag, request: UUID, observed: LakeEvidence) -> InvestigationResult:
    now = datetime.now(UTC)
    storage_failure = (
        observed.status == "blocked" and observed.failure_code in STORAGE_CODES
    )
    evidence = Evidence(
        evidence_id="lake-1",
        source="postgres",
        tool="lake_dataset_metadata",
        entity="publication",
        summary=observed.model_dump_json(),
        observed_at=now,
    )
    return InvestigationResult(
        investigation_id=uuid4(),
        request_id=request,
        dag_id=dag,
        started_at=now,
        completed_at=now,
        status="COMPLETED" if storage_failure else "PARTIAL",
        run_id=observed.run_id,
        run_state="failed"
        if observed.status in ("blocked", "failed")
        else observed.status,
        failed_tasks=["publication"] if storage_failure else [],
        evidence=[evidence],
        hypotheses=[
            Hypothesis(
                classification="STORAGE_UNAVAILABLE",
                evidence_ids=[evidence.evidence_id],
                confidence="HIGH",
            )
        ]
        if storage_failure
        else [],
        summary=(
            "The storage guard blocked a synthetic publication attempt."
            if storage_failure
            else "Catalog evidence did not establish a failed publication."
        ),
        root_cause="STORAGE_UNAVAILABLE" if storage_failure else None,
        confidence="HIGH" if storage_failure else "LOW",
        impact="Only committed manifests are visible to readers.",
        recommended_next_action="Review readiness and the latest committed checkpoint.",
    )
