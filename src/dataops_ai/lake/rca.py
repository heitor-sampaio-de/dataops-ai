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
        "BACKUP_DATABASE_DUMP_FAILED",
        "BACKUP_DESTINATION_CIRCUIT_OPEN",
        "BACKUP_DESTINATION_DENIED",
        "BACKUP_DESTINATION_UNAVAILABLE",
        "BACKUP_SOURCE_CHECKSUM_INVALID",
        "BACKUP_SOURCE_INVALID",
        "BACKUP_RECEIPT_REQUIRED",
        "RECOVERY_KEY_WRAP_FAILED",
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
        "ENCRYPTION_KEY_UNAVAILABLE",
        "CIPHERTEXT_INVALID",
        "OBJECT_INTEGRITY_INVALID",
        "RUSTFS_ACCESS_DENIED",
        "RUSTFS_OBJECT_UNAVAILABLE",
        "ENCRYPTION_MODE_MISMATCH",
        "R2_UNAVAILABLE",
        "R2_CIRCUIT_OPEN",
        "R2_ACCESS_DENIED",
        "R2_OBJECT_UNAVAILABLE",
        "R2_CONFIGURATION_INVALID",
        "R2_QUALIFICATION_ONLY",
        "STORAGE_IO_FAILURE",
        "STORAGE_CIRCUIT_OPEN",
        "MAINTENANCE_ACTIVE",
        "storage_probe_timeout",
        "RUSTFS_UNAVAILABLE",
    }
)


def classification(code: str | None) -> str:
    return {
        "ENCRYPTION_KEY_UNAVAILABLE": "ENCRYPTION_KEY_UNAVAILABLE",
        "CIPHERTEXT_INVALID": "CIPHERTEXT_INVALID",
        "ENCRYPTION_MODE_MISMATCH": "ENCRYPTION_MODE_MISMATCH",
        "schema_drift": "SCHEMA_DRIFT",
        "pipeline_failed": "PIPELINE_FAILURE",
        "volume_unavailable": "STORAGE_VOLUME_MISSING",
        "mount_mismatch": "STORAGE_VOLUME_MISSING",
        "volume_identity_mismatch": "STORAGE_IDENTITY_MISMATCH",
        "STORAGE_IO_FAILURE": "STORAGE_IO_FAILURE",
        "STORAGE_CIRCUIT_OPEN": "STORAGE_CIRCUIT_OPEN",
        "MAINTENANCE_ACTIVE": "MAINTENANCE_ACTIVE",
        "RUSTFS_UNAVAILABLE": "RUSTFS_UNAVAILABLE",
    }.get(code or "", "STORAGE_UNAVAILABLE")


def report(dag: LakeDag, request: UUID, observed: LakeEvidence) -> InvestigationResult:
    now = datetime.now(UTC)
    storage_failure = observed.storage in STORAGE_CODES or (
        observed.status == "blocked" and observed.failure_code in STORAGE_CODES
    )
    classified_failure = storage_failure or (
        observed.status == "failed"
        and observed.failure_code in {"schema_drift", "pipeline_failed"}
    )
    current_code = observed.storage if observed.storage in STORAGE_CODES else None
    category = classification(current_code or observed.failure_code)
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
        status="COMPLETED" if classified_failure else "PARTIAL",
        run_id=observed.run_id,
        run_state="failed"
        if observed.status in ("blocked", "failed")
        else observed.status,
        failed_tasks=["publication"]
        if observed.status in {"blocked", "failed"}
        else [],
        evidence=[evidence],
        hypotheses=[
            Hypothesis(
                classification=category,
                evidence_ids=[evidence.evidence_id],
                confidence="HIGH",
            )
        ]
        if classified_failure
        else [],
        summary=(
            "The catalog recorded a publication or storage failure."
            if classified_failure
            else "Catalog evidence did not establish a failed publication."
        ),
        root_cause=category if classified_failure else None,
        confidence="HIGH" if classified_failure else "LOW",
        impact="Only committed manifests are visible to readers.",
        recommended_next_action="Review readiness and the latest committed checkpoint.",
    )
