"""Synthetic mobile ingestion worker for a future isolated Airflow deployment."""

import os
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit
from uuid import uuid4

from sqlalchemy import create_engine, select, text, update
from sqlalchemy.engine import Engine

from dataops_ai.config.settings import Settings
from dataops_ai.db.models import HealthBatchRecord
from dataops_ai.health.payload import read_batch
from dataops_ai.lake.aws_primary import DATABASE
from dataops_ai.lake.aws_primary import configured_store as aws_store
from dataops_ai.lake.catalog import Catalog
from dataops_ai.lake.mobile import MobilePipeline, bronze_identity
from dataops_ai.lake.operations import require_storage, worker_slot
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.r2 import R2ObjectStore, bind_catalog, configured_store
from dataops_ai.lake.restored_storage import RestoredStore
from dataops_ai.lake.storage import ObjectStore, S3ObjectStore


def _store(role: str) -> ObjectStore:
    if os.environ.get("DATAOPS_LAKE_BACKEND") == "restore":
        return RestoredStore(Settings())
    import boto3
    from botocore.config import Config

    endpoint = os.environ["DATAOPS_LAKE_S3_ENDPOINT"]
    parsed = urlsplit(endpoint)
    if parsed.scheme != "https" or parsed.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("The mobile worker requires a loopback TLS endpoint.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Invalid synthetic S3 endpoint.")
    return S3ObjectStore(
        boto3.client(
            "s3",
            endpoint_url=endpoint,
            verify=os.environ["DATAOPS_LAKE_S3_CA"],
            region_name="us-east-1",
            aws_access_key_id=os.environ[f"DATAOPS_LAKE_{role.upper()}_ACCESS_KEY"],
            aws_secret_access_key=Path(
                os.environ[f"DATAOPS_LAKE_{role.upper()}_SECRET_FILE"]
            )
            .read_text()
            .strip(),
            config=Config(
                s3={"addressing_style": "path"},
                connect_timeout=5,
                read_timeout=30,
                retries={"total_max_attempts": 1},
            ),
        )
    )


def run_mobile(stage: str) -> int:
    with worker_slot():
        return _run_mobile(stage)


def _run_mobile(stage: str) -> int:
    settings = Settings()
    if not settings.health_ingestion_enabled or not settings.health_synthetic_only:
        raise ValueError("Synthetic mobile ingestion worker is disabled.")
    if not settings.lake_enabled:
        raise ValueError("Synthetic lake worker is disabled.")

    def guard() -> None:
        require_storage(settings)

    roles = {
        "bronze": ("bronze",),
        "silver": ("silver",),
        "gold": ("gold",),
        "quality": ("analytics",),
    }[stage]
    backend = os.environ.get("DATAOPS_LAKE_BACKEND")
    cloud: R2ObjectStore | None
    if backend == "aws":
        cloud = aws_store(settings, roles[0])
    elif backend == "r2":
        cloud = configured_store(settings)
    else:
        cloud = None
    check = cloud.guard if cloud else guard
    check()
    engine = create_engine(settings.database_url)
    try:
        if cloud:
            if cloud.provider == "aws":
                bind_catalog(engine, cloud.namespace, database=DATABASE)
            else:
                bind_catalog(engine, cloud.namespace)
        catalog = Catalog(
            engine,
            storage_provider=cloud.provider if cloud else "rustfs",
            storage_namespace=cloud.namespace if cloud else None,
        )
        pipeline = MobilePipeline(
            catalog, {role: cloud if cloud else _store(role) for role in roles}, check
        )
        with engine.begin() as lock:
            acquired: bool = lock.execute(
                text("SELECT pg_try_advisory_xact_lock(66000001)")
            ).scalar_one()
            if not acquired:
                return 0
            return _process(stage, engine, catalog, pipeline)
    finally:
        engine.dispose()


def _process(
    stage: str, engine: Engine, catalog: Catalog, pipeline: MobilePipeline
) -> int:
    if stage == "quality":
        aggregates = pipeline.read_gold()
        if any(row["sample_count"] <= 0 for row in aggregates):
            raise ValueError("Invalid aggregate in committed mobile Gold snapshot.")
        return len(aggregates)
    if stage == "bronze":
        manifests = catalog.published("mobile_health_bronze")
        cursor = manifests[-1]["cursor"] if manifests else 0
        committed = {item["batch"]: item["cursor"] for item in manifests}
        with engine.connect() as connection:
            pending = connection.execute(
                select(
                    HealthBatchRecord.id,
                    HealthBatchRecord.payload,
                    HealthBatchRecord.device_id,
                    HealthBatchRecord.batch_id,
                )
                .where(HealthBatchRecord.status == "accepted")
                .order_by(HealthBatchRecord.accepted_at, HealthBatchRecord.id)
                .limit(100)
            ).all()
        for row in pending:
            try:
                batch = read_batch(row.payload, str(row.device_id), row.batch_id)
            except StorageUnavailable as exc:
                catalog.record_run(
                    str(uuid4()), "mobile_health_bronze", "blocked", exc.code
                )
                raise
            published_at_cursor = committed.get(bronze_identity(batch))
            if published_at_cursor is None:
                pipeline.publish_bronze(batch, cursor)
                cursor += 1
                published_at_cursor = cursor
            pipeline.guard()
            with engine.begin() as connection:
                connection.execute(
                    update(HealthBatchRecord)
                    .where(HealthBatchRecord.id == row.id)
                    .values(status="bronze", publication_cursor=published_at_cursor)
                )
        return len(pending)
    if stage == "silver":
        processed = pipeline.transform_silver()
        previous = "bronze"
    else:
        processed = int(pipeline.transform_gold())
        previous = "silver"
    manifests = catalog.published(f"mobile_health_{stage}")
    if manifests:
        pipeline.guard()
        with engine.begin() as connection:
            connection.execute(
                update(HealthBatchRecord)
                .where(
                    HealthBatchRecord.status == previous,
                    HealthBatchRecord.publication_cursor <= manifests[-1]["cursor"],
                )
                .values(status=stage, processed_at=datetime.now(UTC))
            )
    return processed
