"""Cumulative synthetic pipeline benchmark against a fresh disposable catalog."""

import json
import os
import resource
import shutil
from collections import Counter
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter, process_time
from typing import Any
from uuid import uuid4

from sqlalchemy import create_engine, func, select

from dataops_ai.config.settings import Settings
from dataops_ai.lake.catalog import Catalog, manifests
from dataops_ai.lake.pipeline import Pipeline
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.r2 import (
    R2Config,
    R2ObjectStore,
    bind_catalog,
    qualification_state,
)


def catalog_count(engine: Any) -> int:
    with engine.connect() as conn:
        return int(conn.scalar(select(func.count()).select_from(manifests)))


def benchmark() -> None:
    settings = Settings()
    state = qualification_state(settings)
    config = R2Config.load()
    client = config.client()
    operations: Counter[str] = Counter()

    def track(model: Any, **_kwargs: Any) -> None:
        operations[model.name] += 1

    client.meta.events.register("before-call.s3", track)
    namespace = "qualification/" + uuid4().hex
    store = R2ObjectStore(config, client, namespace, state)
    engine = create_engine(settings.database_url, hide_parameters=True)
    try:
        if catalog_count(engine):
            raise ValueError("Benchmark requires a fresh disposable catalog.")
        bind_catalog(engine, namespace)
        print(json.dumps({"namespace": namespace}), flush=True)
        with TemporaryDirectory(dir=state.parent) as scratch:
            pipe = Pipeline(
                Catalog(engine, storage_provider="r2", storage_namespace=namespace),
                dict.fromkeys(
                    ("bronze", "silver", "gold", "quarantine", "analytics"), store
                ),
                store.guard,
                Path(scratch),
            )
            start = 0
            for stop in (1000, 10000, 100000):
                wall = perf_counter()
                cpu = process_time()
                assert pipe.ingest(start, stop)
                assert pipe.transform("silver") == 1
                assert pipe.transform("gold") == 1
                assert sum(row["sample_count"] for row in pipe.read_gold()) == stop
                before = catalog_count(engine)
                assert not pipe.ingest(start, stop)
                assert catalog_count(engine) == before
                elapsed = perf_counter() - wall
                listed = client.list_objects_v2(
                    Bucket=config.bucket, Prefix=namespace + "/", MaxKeys=100
                )
                assert not listed.get("IsTruncated", False)
                objects = listed["Contents"]
                stored = sum(item["Size"] for item in objects)
                class_a = operations["PutObject"] + operations["ListObjectsV2"]
                class_b = operations["HeadBucket"] + operations["GetObject"]
                print(
                    json.dumps(
                        {
                            "records_total": stop,
                            "records_added": stop - start,
                            "wall_s": round(elapsed, 3),
                            "cpu_s": round(process_time() - cpu, 3),
                            "records_per_s": round((stop - start) / elapsed),
                            "peak_rss_native": resource.getrusage(
                                resource.RUSAGE_SELF
                            ).ru_maxrss,
                            "disk_free_bytes": shutil.disk_usage(scratch).free,
                            "stored_bytes": stored,
                            "manifests": before,
                            "class_a_cumulative": class_a,
                            "class_b_cumulative": class_b,
                            "operations_usd_before_quotas": round(
                                (class_a * 4.5 + class_b * 0.36) / 1e6, 8
                            ),
                            "storage_usd_per_month_before_quotas": round(
                                stored / 1e9 * 0.015, 8
                            ),
                        }
                    ),
                    flush=True,
                )
                start = stop
    finally:
        engine.dispose()


def main() -> int:
    from botocore.exceptions import BotoCoreError, ClientError
    from sqlalchemy.exc import SQLAlchemyError

    try:
        benchmark()
    except (
        AssertionError,
        BotoCoreError,
        ClientError,
        OSError,
        SQLAlchemyError,
        StorageUnavailable,
        ValueError,
    ) as exc:
        print("R2 benchmark did not pass:", type(exc).__name__, flush=True)
        return 1
    return 0


if __name__ == "__main__":
    if os.environ.get("DATAOPS_LAKE_BACKEND") != "r2":
        raise SystemExit("Explicitly select DATAOPS_LAKE_BACKEND=r2.")
    raise SystemExit(main())
