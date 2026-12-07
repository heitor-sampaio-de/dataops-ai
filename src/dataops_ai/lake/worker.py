"""Trusted synthetic worker entry point for a macOS Airflow worker."""

import os
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlsplit

from sqlalchemy import create_engine

from dataops_ai.config.settings import Settings
from dataops_ai.lake.catalog import Catalog
from dataops_ai.lake.operations import require_storage
from dataops_ai.lake.pipeline import Pipeline
from dataops_ai.lake.r2 import (
    R2Config,
    R2ObjectStore,
    bind_catalog,
    qualification_state,
)
from dataops_ai.lake.storage import S3ObjectStore


def run(stage: str, start: int = 0, stop: int = 100_000) -> object:
    backend = os.environ.get("DATAOPS_LAKE_BACKEND", "rustfs")
    if backend == "r2":
        return run_r2(stage, start, stop)
    if backend != "rustfs":
        raise ValueError("Unknown lake storage backend.")
    import boto3
    from botocore.config import Config

    settings = Settings()
    if not settings.lake_enabled:
        raise ValueError("Synthetic lake worker is disabled.")

    def guard() -> None:
        require_storage(settings)

    guard()
    endpoint = os.environ["DATAOPS_LAKE_S3_ENDPOINT"]
    parsed = urlsplit(endpoint)
    if parsed.scheme != "https" or parsed.hostname not in ("localhost", "127.0.0.1"):
        raise ValueError("The synthetic worker requires a loopback TLS endpoint.")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("Invalid synthetic S3 endpoint.")
    roles = {
        "bronze": ("bronze", "quarantine"),
        "silver": ("silver",),
        "gold": ("gold",),
        "quality": ("analytics",),
    }[stage]
    stores = {
        role: S3ObjectStore(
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
                ),
            )
        )
        for role in roles
    }
    engine = create_engine(settings.database_url)
    try:
        pipeline = Pipeline(
            Catalog(engine),
            stores,
            guard,
            settings.lake_mount / "dataops-ai" / "query-tmp",
        )
        if stage == "bronze":
            return pipeline.ingest(start, stop)
        if stage in ("silver", "gold"):
            return pipeline.transform(stage)
        rows = pipeline.read_gold()
        if not rows or any(row["sample_count"] <= 0 for row in rows):
            raise ValueError("Synthetic Gold data quality check failed.")
        return {
            "aggregate_rows": len(rows),
            "records": sum(r["sample_count"] for r in rows),
        }
    finally:
        engine.dispose()


def run_r2(stage: str, start: int, stop: int) -> object:
    settings = Settings()
    state = qualification_state(settings)
    configuration = R2Config.load()
    namespace = os.environ["DATAOPS_R2_NAMESPACE"]
    store = R2ObjectStore(configuration, configuration.client(), namespace, state)
    store.guard()
    engine = create_engine(settings.database_url)
    try:
        bind_catalog(engine, namespace)
        with TemporaryDirectory(dir=state.parent) as scratch:
            pipeline = Pipeline(
                Catalog(engine),
                dict.fromkeys(
                    ("bronze", "silver", "gold", "quarantine", "analytics"), store
                ),
                store.guard,
                Path(scratch),
            )
            if stage == "bronze":
                return pipeline.ingest(start, stop)
            if stage in ("silver", "gold"):
                return pipeline.transform(stage)
            if stage == "quality":
                return sum(row["sample_count"] for row in pipeline.read_gold())
            raise ValueError("Unknown synthetic pipeline stage.")
    finally:
        engine.dispose()
