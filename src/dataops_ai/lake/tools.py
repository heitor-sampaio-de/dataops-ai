"""Bounded, redacted catalog evidence for the agent."""

import asyncio
from typing import Literal

from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine

from dataops_ai.approvals.models import RiskLevel
from dataops_ai.config.settings import Settings
from dataops_ai.lake.catalog import checkpoints, datasets, manifests, runs
from dataops_ai.lake.operations import require_storage
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.tools.base import Tool, ToolContext, ToolSpec


class LakeArguments(BaseModel, extra="forbid"):
    dataset: Literal[
        "personal_health_bronze",
        "personal_health_silver",
        "personal_health_gold",
        "mobile_health_bronze",
        "mobile_health_silver",
        "mobile_health_gold",
    ]


class LakeEvidence(BaseModel):
    storage: str
    storage_provider: Literal["rustfs", "r2"] | None = None
    freshness: str | None = None
    status: str | None = None
    run_id: str | None = None
    failure_code: str | None = None
    schema_version: int | None = None
    partition: str | None = None
    cursor: int | None = None
    ingestion_lag_records: int | None = None
    missing_partition_starts: list[int] = []
    schema_drift: bool = False
    quality: dict[str, int] = {}
    parent_batches: list[str] = []


class LakeMetadataTool(Tool[LakeArguments]):
    spec = ToolSpec(
        name="lake_dataset_metadata",
        scope="POSTGRES_METADATA",
        risk_level=RiskLevel.READ_ONLY,
        description="Inspect synthetic lake freshness, runs and publication metadata.",
        data_available=(
            "storage status",
            "quality counts",
            "schema version",
            "lineage",
        ),
    )
    arguments_model = LakeArguments

    def __init__(self, settings: Settings, database: AsyncEngine) -> None:
        self.settings = settings
        self.database = database

    async def execute(
        self, context: ToolContext, arguments: LakeArguments
    ) -> LakeEvidence:
        try:
            await asyncio.to_thread(
                require_storage, self.settings, record_failure=False
            )
        except StorageUnavailable as exc:
            storage = exc.code
        else:
            storage = "ok"
        upstream = {
            "personal_health_silver": "personal_health_bronze",
            "personal_health_gold": "personal_health_silver",
            "mobile_health_silver": "mobile_health_bronze",
            "mobile_health_gold": "mobile_health_silver",
        }.get(arguments.dataset)
        async with self.database.connect() as conn:
            upstream_cursor: int | None = None
            if upstream:
                upstream_cursor = (
                    await conn.execute(
                        select(checkpoints.c.cursor).where(
                            checkpoints.c.dataset == upstream
                        )
                    )
                ).scalar_one_or_none()
            partitions = (
                await conn.execute(
                    select(manifests.c.cursor, manifests.c.partition)
                    .where(manifests.c.dataset == arguments.dataset)
                    .order_by(manifests.c.cursor.desc())
                    .limit(21)
                )
            ).all()
            data = (
                await conn.execute(
                    select(datasets.c.fresh_at).where(
                        datasets.c.name == arguments.dataset
                    )
                )
            ).scalar_one_or_none()
            latest = (
                await conn.execute(
                    select(runs.c.status, runs.c.code, runs.c.id)
                    .where(runs.c.dataset == arguments.dataset)
                    .order_by(runs.c.recorded_at.desc())
                    .limit(1)
                )
            ).first()
            manifest = (
                await conn.execute(
                    select(
                        manifests.c.schema_version,
                        manifests.c.partition,
                        manifests.c.cursor,
                        manifests.c.quality,
                        manifests.c.parents,
                        manifests.c.objects,
                    )
                    .where(manifests.c.dataset == arguments.dataset)
                    .order_by(manifests.c.cursor.desc())
                    .limit(1)
                )
            ).first()
        evidence = LakeEvidence(
            storage=storage, freshness=data.isoformat() if data else None
        )
        if upstream_cursor is not None:
            evidence.ingestion_lag_records = max(
                0, upstream_cursor - (partitions[0].cursor if partitions else 0)
            )
        for newer, older in zip(partitions, partitions[1:], strict=False):
            if newer.partition != f"offset-{older.cursor}":
                evidence.missing_partition_starts.append(older.cursor)
        if latest:
            evidence.run_id = latest.id
            evidence.status = latest.status
            evidence.failure_code = latest.code
            evidence.schema_drift = latest.code == "schema_drift"
        if manifest:
            evidence.schema_version = manifest.schema_version
            evidence.partition = manifest.partition
            evidence.cursor = manifest.cursor
            evidence.quality = {
                key: value
                for key, value in manifest.quality.items()
                if key
                in {
                    "accepted",
                    "invalid",
                    "duplicates",
                    "late",
                    "deleted",
                    "received",
                    "tombstone_events",
                    "suppressed",
                    "source_freshness_epoch",
                    "interval_conflicts",
                }
                and type(value) is int
            }
            evidence.parent_batches = manifest.parents
            providers = {
                item.get("storage_provider", "rustfs") for item in manifest.objects
            }
            if providers == {"r2"}:
                evidence.storage_provider = "r2"
            elif providers == {"rustfs"}:
                evidence.storage_provider = "rustfs"
        return evidence
