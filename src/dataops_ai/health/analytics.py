"""Read-only queries over committed synthetic Gold snapshots."""

import asyncio
import os
from collections import defaultdict
from typing import Literal
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, Field, field_validator
from sqlalchemy import create_engine

from dataops_ai.approvals.models import RiskLevel
from dataops_ai.config.settings import Settings
from dataops_ai.lake.aws_primary import configured_store as aws_store
from dataops_ai.lake.catalog import Catalog
from dataops_ai.lake.mobile import MobilePipeline
from dataops_ai.lake.mobile_metrics import report_time
from dataops_ai.lake.mobile_worker import _store
from dataops_ai.lake.operations import require_storage, worker_slot
from dataops_ai.lake.r2 import R2ObjectStore, configured_store
from dataops_ai.tools.base import Tool, ToolContext, ToolSpec


class AnalyticsArguments(BaseModel, extra="forbid"):
    metric: Literal[
        "heart_rate",
        "oxygen_saturation",
        "sleep",
        "body_temperature",
        "steps",
        "hrv_rmssd",
    ]
    timezone: str = Field(default="UTC", max_length=80)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, name: str) -> str:
        try:
            ZoneInfo(name)
        except (ValueError, ZoneInfoNotFoundError):
            raise ValueError("expected an IANA time zone") from None
        return name


class AnalyticsSample(BaseModel):
    start: str
    end: str
    value: float
    unit: str
    stage: str


class AnalyticsEvidence(BaseModel):
    metric: str
    timezone: str
    row_count: int
    recent: list[AnalyticsSample]
    totals_by_stage: dict[str, float]
    steps: float | None
    excluded_conflicts: int


class MobileAnalyticsTool(Tool[AnalyticsArguments]):
    spec = ToolSpec(
        name="synthetic_mobile_analytics",
        description="Read synthetic HealthKit Gold series and interval totals.",
        risk_level=RiskLevel.READ_ONLY,
        data_available=(
            "six mobile metrics",
            "recent time series",
            "sleep stage and step totals",
        ),
    )
    arguments_model = AnalyticsArguments

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def _read(self, arguments: AnalyticsArguments) -> AnalyticsEvidence:
        with worker_slot():
            backend = os.environ.get("DATAOPS_LAKE_BACKEND")
            cloud: R2ObjectStore | None
            if backend == "aws":
                cloud = aws_store(self.settings, "analytics")
            elif backend == "r2":
                cloud = configured_store(self.settings)
            else:
                cloud = None

            def guard() -> None:
                require_storage(self.settings, record_failure=False)

            guard()
            engine = create_engine(self.settings.database_url, hide_parameters=True)
            try:
                catalog = Catalog(
                    engine,
                    storage_provider=cloud.provider if cloud else "rustfs",
                    storage_namespace=cloud.namespace if cloud else None,
                )
                pipeline = MobilePipeline(
                    catalog,
                    {"analytics": cloud if cloud else _store("analytics")},
                    guard,
                )
                rows = [
                    row
                    for row in (
                        pipeline.read_gold(arguments.metric)
                        if backend == "aws"
                        else pipeline.read_gold()
                    )
                    if row["metric_type"] == arguments.metric and "start_utc" in row
                ]
            finally:
                engine.dispose()
        stage_seconds: dict[str, float] = defaultdict(float)
        conflicts = 0
        steps = 0.0
        for row in rows:
            if row["stage"] == "conflict":
                conflicts += 1
            elif arguments.metric == "sleep":
                stage_seconds[row["stage"]] += row["value_sum"]
            elif arguments.metric == "steps":
                steps += row["value_sum"]
        return AnalyticsEvidence(
            metric=arguments.metric,
            timezone=arguments.timezone,
            row_count=len(rows),
            recent=[
                AnalyticsSample(
                    start=report_time(row["start_utc"], arguments.timezone),
                    end=report_time(row["end_utc"], arguments.timezone),
                    value=row["value_sum"],
                    unit=row["unit"],
                    stage=row["stage"],
                )
                for row in rows[-30:]
            ],
            totals_by_stage=stage_seconds,
            steps=steps if arguments.metric == "steps" else None,
            excluded_conflicts=conflicts,
        )

    async def execute(
        self, context: ToolContext, arguments: AnalyticsArguments
    ) -> AnalyticsEvidence:
        return await asyncio.to_thread(self._read, arguments)
