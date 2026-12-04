from collections.abc import Callable
from typing import Any

import pytest

from dataops_ai.health.contracts import HealthBatch
from dataops_ai.lake.mobile import MobilePipeline, logical_id, rows

DEVICE = "00000000-0000-4000-8000-000000000001"
TIME = "2026-12-02T12:00:00Z"


class MemoryStore:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}

    def put(self, bucket: str, key: str, data: bytes) -> None:
        self.objects[(bucket, key)] = data

    def get(self, bucket: str, key: str) -> bytes:
        return self.objects[(bucket, key)]


class MemoryCatalog:
    def __init__(self) -> None:
        self.manifests: dict[str, list[dict[str, Any]]] = {}
        self.runs: list[tuple[str, str, str, str | None]] = []

    def publish(
        self,
        *,
        dataset: str,
        layer: str,
        batch: str,
        cursor: int,
        start: int,
        watermark: int,
        schema_version: int,
        schema: dict[str, str],
        partition: str,
        parents: list[str],
        stage: Callable[[int], tuple[list[dict[str, Any]], dict[str, int]]],
        guard: Callable[[], None],
    ) -> bool:
        published = self.manifests.setdefault(dataset, [])
        if any(item["batch"] == batch for item in published):
            return False
        assert start == (published[-1]["cursor"] if published else 0)
        objects, quality = stage(watermark)
        published.append(
            {
                "dataset": dataset,
                "layer": layer,
                "batch": batch,
                "cursor": cursor,
                "schema_version": schema_version,
                "schema": schema,
                "partition": partition,
                "parents": parents,
                "objects": objects,
                "quality": quality,
            }
        )
        guard()
        return True

    def published(self, dataset: str) -> list[dict[str, Any]]:
        return self.manifests.get(dataset, [])

    def record_run(
        self, run_id: str, dataset: str, status: str, code: str | None
    ) -> None:
        self.runs.append((run_id, dataset, status, code))


def quantity(batch_id: str = "batch-1") -> HealthBatch:
    return HealthBatch.model_validate(
        {
            "batch_id": batch_id,
            "device_id": DEVICE,
            "created_at": TIME,
            "synthetic": True,
            "records": [
                {
                    "record_type": "quantity",
                    "record_id": "synthetic-sample-1",
                    "device_id": DEVICE,
                    "source_application": "synthetic.health",
                    "metric_type": "heart_rate",
                    "start_time": TIME,
                    "end_time": TIME,
                    "value": 72.0,
                    "unit": "count/min",
                }
            ],
        }
    )


def deletion() -> HealthBatch:
    return HealthBatch.model_validate(
        {
            "batch_id": "batch-2",
            "device_id": DEVICE,
            "created_at": TIME,
            "synthetic": True,
            "records": [
                {
                    "record_type": "deleted",
                    "record_id": "synthetic-deletion-1",
                    "device_id": DEVICE,
                    "source_application": "synthetic.health",
                    "deleted_record_id": "synthetic-sample-1",
                    "deletion_time": TIME,
                    "operation": "delete",
                }
            ],
        }
    )


def test_logical_identity_does_not_include_collecting_device() -> None:
    first = rows(quantity())[0]
    assert first["logical_id"] == logical_id("synthetic.health", "synthetic-sample-1")


def test_mobile_pipeline_propagates_deletion_to_gold_snapshot() -> None:
    pytest.importorskip("pyarrow")
    pytest.importorskip("duckdb")
    catalog = MemoryCatalog()
    store = MemoryStore()
    pipeline = MobilePipeline(
        catalog,
        {"bronze": store, "silver": store, "gold": store},
        lambda: None,
    )

    assert pipeline.publish_bronze(quantity(), 0)
    assert pipeline.publish_bronze(deletion(), 1)
    assert pipeline.transform_silver() == 2
    assert pipeline.transform_gold()

    manifest = catalog.published("mobile_health_gold")[-1]
    assert manifest["quality"] == {"accepted": 0, "deleted": 1}
    assert manifest["parents"] == [
        entry["batch"] for entry in catalog.published("mobile_health_silver")
    ]
    assert catalog.runs[-1][2:] == ("published", None)


def test_mobile_pipeline_is_idempotent() -> None:
    pytest.importorskip("pyarrow")
    catalog = MemoryCatalog()
    store = MemoryStore()
    pipeline = MobilePipeline(
        catalog,
        {"bronze": store, "silver": store, "gold": store},
        lambda: None,
    )

    assert pipeline.publish_bronze(quantity(), 0)
    assert not pipeline.publish_bronze(quantity(), 0)
    assert len(catalog.published("mobile_health_bronze")) == 1
