from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

Cause = Literal[
    "SCHEMA_DRIFT",
    "UNEXPECTED_NULL",
    "DUPLICATE_KEY",
    "MISSING_SOURCE_DATA",
    "BAD_SQL",
    "API_FAILURE",
    "TIMEOUT",
    "DATA_QUALITY_FAILURE",
]
Resolution = Literal[
    "schema_contract_updated",
    "source_data_corrected",
    "query_corrected",
    "dependency_recovered",
    "configuration_corrected",
    "confirmed_other",
]


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    cause: Cause
    resolution: Resolution


class HistoricalIncident(BaseModel):
    incident_id: UUID
    environment: str
    source: str
    dag_id: str
    task_id: str
    category: str
    occurrence_count: int
    first_seen: datetime
    last_seen: datetime
    reason: Literal["exact_signature", "specific_shared_signature", "incident_history"]
    confirmed_cause: str | None
    resolution: str | None
    confirmed_at: datetime | None


class Occurrence(BaseModel):
    run_id: str
    investigation_id: UUID | None
    observed_at: datetime
    confidence: str
    status: str
