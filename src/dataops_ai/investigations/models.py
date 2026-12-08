from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from dataops_ai.memory.models import HistoricalIncident
from dataops_ai.playground.tools import DagName, Identifier

Status = Literal["PENDING", "RUNNING", "COMPLETED", "PARTIAL", "FAILED"]
Confidence = Literal["HIGH", "MEDIUM", "LOW"]
LakeDag = Literal[
    "dataops_independent_backup",
    "personal_health_ingestion",
    "personal_health_silver",
    "personal_health_gold",
    "personal_health_data_quality",
    "mobile_health_ingestion",
    "mobile_health_silver",
    "mobile_health_gold",
]


class InvestigationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    query: str = Field(min_length=1, max_length=8000)
    dag_id: DagName | LakeDag | None = None
    run_id: Identifier | None = None
    incident_id: UUID | None = None


class Step(BaseModel):
    tool: str
    arguments: dict[str, object]
    outcome: Literal["OK", "UNAVAILABLE"]


class Evidence(BaseModel):
    evidence_id: str
    source: Literal["airflow", "postgres"]
    tool: str
    entity: str
    summary: str
    observed_at: datetime
    reliability: Literal["DIRECT", "DERIVED", "INFERRED"] = "DIRECT"


class Hypothesis(BaseModel):
    classification: str
    evidence_ids: list[str]
    confidence: Confidence


class InvestigationResult(BaseModel):
    investigation_id: UUID
    request_id: UUID
    incident_id: UUID | None = None
    dag_id: DagName | LakeDag
    started_at: datetime
    completed_at: datetime
    status: Status
    run_id: str | None = None
    run_state: str | None = None
    failed_tasks: list[str] = Field(default_factory=list)
    steps: list[Step] = Field(default_factory=list)
    evidence: list[Evidence] = Field(default_factory=list)
    historical_incidents: list[HistoricalIncident] = Field(default_factory=list)
    hypotheses: list[Hypothesis] = Field(default_factory=list)
    summary: str
    root_cause: str | None = None
    confidence: Confidence = "LOW"
    impact: str
    limitations: list[str] = Field(default_factory=list)
    recommended_next_action: str


class MetadataPlan(BaseModel):
    model_config = ConfigDict(extra="forbid")
    inspection: Literal["describe", "stats", "none"]
