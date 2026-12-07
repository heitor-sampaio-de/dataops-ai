"""Bounded operational metadata for mobile synchronization investigations."""

from datetime import datetime

from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncEngine

from dataops_ai.approvals.models import RiskLevel
from dataops_ai.db.models import HealthAuditEvent, HealthBatchRecord, HealthDevice
from dataops_ai.lake.catalog import runs
from dataops_ai.tools.base import Tool, ToolContext, ToolSpec


class HealthSyncArguments(BaseModel, extra="forbid"):
    pass


class HealthSyncEvidence(BaseModel):
    server_observed: bool = True
    active_devices: int
    accepted_batches: int
    processing_status_counts: dict[str, int]
    last_device_activity: datetime | None
    last_batch_accepted: datetime | None
    client_queue_state: str = "not_reported"
    raw_payload_access: bool = False
    records_by_status: dict[str, int]
    replay_rate: float
    quarantined_batch_rate: float
    mean_processing_seconds: float | None
    publication_failures: dict[str, int]


class HealthSyncMetadataTool(Tool[HealthSyncArguments]):
    spec = ToolSpec(
        name="health_sync_metadata",
        scope="POSTGRES_METADATA",
        risk_level=RiskLevel.READ_ONLY,
        description=(
            "Inspect redacted server-observed device and mobile batch status metadata."
        ),
        data_available=(
            "active device count",
            "batch status counts",
            "last device activity",
            "last accepted batch",
        ),
    )
    arguments_model = HealthSyncArguments

    def __init__(self, database: AsyncEngine) -> None:
        self.database = database

    async def execute(
        self, context: ToolContext, arguments: HealthSyncArguments
    ) -> HealthSyncEvidence:
        async with self.database.connect() as connection:
            active_devices = (
                await connection.execute(
                    select(func.count())
                    .select_from(HealthDevice)
                    .where(HealthDevice.revoked_at.is_(None))
                )
            ).scalar_one()
            last_activity = (
                await connection.execute(select(func.max(HealthDevice.last_seen_at)))
            ).scalar_one()
            last_batch = (
                await connection.execute(
                    select(func.max(HealthBatchRecord.accepted_at))
                )
            ).scalar_one()
            statuses = (
                await connection.execute(
                    select(
                        HealthBatchRecord.status,
                        func.count(),
                        func.sum(HealthBatchRecord.record_count),
                    )
                    .group_by(HealthBatchRecord.status)
                    .order_by(HealthBatchRecord.status)
                )
            ).all()
            replay_count = (
                await connection.scalar(
                    select(func.count())
                    .select_from(HealthAuditEvent)
                    .where(
                        HealthAuditEvent.event_type == "batch_replay",
                        HealthAuditEvent.outcome == "duplicate",
                    )
                )
                or 0
            )
            mean_processing = await connection.scalar(
                select(
                    func.avg(
                        func.extract(
                            "epoch",
                            HealthBatchRecord.processed_at
                            - HealthBatchRecord.accepted_at,
                        )
                    )
                ).where(HealthBatchRecord.status == "gold")
            )
            failures = (
                await connection.execute(
                    select(runs.c.code, func.count())
                    .where(
                        runs.c.dataset.startswith("mobile_health_", autoescape=True),
                        runs.c.status.in_(("failed", "blocked")),
                    )
                    .group_by(runs.c.code)
                )
            ).all()
        counts = {status: count for status, count, _ in statuses}
        total = sum(counts.values())
        return HealthSyncEvidence(
            active_devices=active_devices,
            accepted_batches=sum(counts.values()),
            processing_status_counts=counts,
            last_device_activity=last_activity,
            last_batch_accepted=last_batch,
            records_by_status={status: int(records) for status, _, records in statuses},
            publication_failures={
                code if isinstance(code, str) else "unknown": count
                for code, count in failures
                if isinstance(count, int)
            },
            replay_rate=replay_count / max(1, replay_count + total),
            quarantined_batch_rate=counts.get("quarantined", 0) / max(1, total),
            mean_processing_seconds=float(mean_processing)
            if mean_processing is not None
            else None,
        )
