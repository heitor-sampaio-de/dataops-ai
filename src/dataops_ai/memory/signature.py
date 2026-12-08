import json
import re
from dataclasses import dataclass
from datetime import datetime
from hashlib import sha256

from dataops_ai.investigations.evidence import classifications
from dataops_ai.investigations.models import InvestigationResult

VERSION = 1
SOURCE = "airflow"
IDENTIFIER = re.compile(r"^[A-Za-z0-9_][A-Za-z0-9_.:+-]{0,249}$")
FIELDS = {
    "TIMEOUT": r"\b(statement|task|connection|read) timeout\b",
    "DATA_QUALITY_FAILURE": r"reconciliation failed: (staged gross_sales) actual=",
    "UNEXPECTED_NULL": r"required field ([a-z_][a-z0-9_]{0,62})\b",
    "DUPLICATE_KEY": r"duplicate ([a-z_][a-z0-9_]{0,62})\b",
    "API_FAILURE": r"http(?: error)? ([45][0-9]{2})\b",
    "BAD_SQL": r'column "([a-z_][a-z0-9_]{0,62})" does not exist',
    "MISSING_SOURCE_DATA": r"expected ([a-z_][a-z0-9_]{0,62}) source batch is missing",
}
COLUMN = re.compile(r"['\"]([a-z_][a-z0-9_]{0,62})['\"]")


@dataclass(frozen=True)
class Fingerprint:
    task_id: str
    category: str
    signature: str
    exact: str
    execution: str


def digest(*parts: str) -> str:
    return sha256(json.dumps(parts, separators=(",", ":")).encode()).hexdigest()


def fingerprints(report: InvestigationResult, environment: str) -> list[Fingerprint]:
    if (
        report.run_state != "failed"
        or not report.run_id
        or not IDENTIFIER.fullmatch(report.run_id)
    ):
        return []
    if report.dag_id == "dataops_independent_backup" or report.dag_id.startswith(
        ("personal_health_", "mobile_health_")
    ):
        for item in report.evidence:
            if item.tool != "lake_dataset_metadata" or item.reliability != "DIRECT":
                continue
            from dataops_ai.lake.rca import STORAGE_CODES, classification
            from dataops_ai.lake.tools import LakeEvidence

            try:
                evidence = LakeEvidence.model_validate_json(item.summary)
            except ValueError:
                continue
            if evidence.run_id == report.run_id and (
                evidence.status == "blocked"
                and evidence.failure_code in STORAGE_CODES
                or evidence.status == "failed"
                and evidence.failure_code in {"schema_drift", "pipeline_failed"}
            ):
                category = classification(evidence.failure_code)
                scope = (environment, SOURCE, report.dag_id, "publication")
                signature = f"{category}:{evidence.failure_code}"
                return [
                    Fingerprint(
                        "publication",
                        category,
                        signature,
                        digest(str(VERSION), *scope, signature),
                        digest(*scope, report.run_id),
                    )
                ]
        return []
    fingerprints_by_task: dict[str, Fingerprint] = {}
    for item in report.evidence:
        task = item.entity
        if (
            item.tool != "airflow_get_task_logs"
            or item.reliability != "DIRECT"
            or task not in report.failed_tasks
            or not IDENTIFIER.fullmatch(task)
        ):
            continue
        log = item.summary.lower()
        kinds = classifications(log)
        if len(kinds) != 1:
            continue
        category = kinds[0]
        detail = ""
        if category in FIELDS and (match := re.search(FIELDS[category], log)):
            detail = match[1]
        if category == "SCHEMA_DRIFT":
            match = re.search(r"expected (\[[^\]]+\]), observed (\[[^\]]+\])", log)
            if match:
                expected = set(COLUMN.findall(match[1]))
                observed = set(COLUMN.findall(match[2]))
                if expected and observed and expected != observed:
                    detail = digest(
                        *sorted(observed - expected), "-", *sorted(expected - observed)
                    )
        if not detail:
            continue
        signature = f"{category}:{detail}"
        scope = (environment, SOURCE, report.dag_id, task)
        fingerprints_by_task[task] = Fingerprint(
            task,
            category,
            signature,
            digest(str(VERSION), *scope, signature),
            digest(*scope, report.run_id),
        )
    return sorted(fingerprints_by_task.values(), key=lambda stamp: stamp.execution)


def occurrence_time(report: InvestigationResult) -> datetime:
    """Use the Airflow run timestamp when retained as direct evidence."""
    for item in report.evidence:
        if item.tool != "airflow_get_dag_run" or item.reliability != "DIRECT":
            continue
        try:
            data = json.loads(item.summary)
            if not isinstance(data, dict) or data.get("dag_run_id") != report.run_id:
                continue
            value = data.get("end_date") or data.get("start_date")
            if isinstance(value, str):
                timestamp = datetime.fromisoformat(value)
                if timestamp.tzinfo is not None and timestamp <= report.completed_at:
                    return timestamp
        except ValueError:
            continue
    return report.completed_at
