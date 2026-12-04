"""Typed mobile-health adapter reusing immutable objects and catalog publication."""

import json
from collections.abc import Callable, Mapping
from hashlib import sha256
from typing import Any, Protocol
from uuid import uuid4

from dataops_ai.health.contracts import HealthBatch
from dataops_ai.lake.operations import guarded_query
from dataops_ai.lake.pipeline import _arrow, _unpack, parquet
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.storage import ObjectStore

MOBILE_SCHEMA = {
    "logical_id": "string",
    "record_id": "string",
    "record_type": "string",
    "operation": "string",
    "target_logical_id": "string",
    "source_application": "string",
    "metric_type": "string",
    "start_time": "string",
    "end_time": "string",
    "value": "double",
    "unit": "string",
    "stage": "string",
    "activity_type": "string",
    "duration_seconds": "double",
    "total_energy_kcal": "double",
    "metadata_json": "string",
}
MOBILE_GOLD_SCHEMA = {
    "metric_type": "string",
    "sample_count": "int64",
    "value_sum": "double",
}


def logical_id(source_application: str, record_id: str) -> str:
    return sha256(f"apple_health:{source_application}:{record_id}".encode()).hexdigest()


def bronze_identity(batch: HealthBatch) -> str:
    return sha256(
        f"mobile_health_bronze:1:{batch.device_id}:{batch.batch_id}".encode()
    ).hexdigest()


def rows(batch: HealthBatch) -> list[dict[str, Any]]:
    result = []
    for record in batch.records:
        value = record.model_dump(mode="json", exclude_none=True)
        deleted = value.get("deleted_record_id")
        result.append(
            {
                "logical_id": logical_id(
                    value["source_application"], value["record_id"]
                ),
                "record_id": value["record_id"],
                "record_type": value["record_type"],
                "operation": value["operation"],
                "target_logical_id": logical_id(value["source_application"], deleted)
                if deleted
                else "",
                "source_application": value["source_application"],
                "metric_type": value.get("metric_type", "deleted"),
                "start_time": value.get("start_time", value.get("deletion_time", "")),
                "end_time": value.get("end_time", value.get("deletion_time", "")),
                "value": value.get("value"),
                "unit": value.get("unit", ""),
                "stage": value.get("stage", ""),
                "activity_type": value.get("activity_type", ""),
                "duration_seconds": value.get("duration_seconds"),
                "total_energy_kcal": value.get("total_energy_kcal"),
                "metadata_json": json.dumps(
                    value.get("metadata", {}), sort_keys=True, separators=(",", ":")
                ),
            }
        )
    return result


def aggregate_mobile(records: list[dict[str, Any]]) -> list[dict[str, Any]]:
    import duckdb

    pa, _ = _arrow()
    table = pa.Table.from_pylist(records, schema=pa.schema(list(MOBILE_SCHEMA.items())))
    with duckdb.connect(
        config={
            "memory_limit": "256MB",
            "threads": "2",
            "max_temp_directory_size": "0B",
            "enable_external_access": "false",
        }
    ) as connection:
        connection.register("current_samples", table)
        return [
            {"metric_type": metric, "sample_count": count, "value_sum": total}
            for metric, count, total in connection.execute(
                "SELECT metric_type, count(*), sum(coalesce(value, 0)) "
                "FROM current_samples GROUP BY metric_type ORDER BY metric_type"
            ).fetchall()
        ]


class MobileCatalog(Protocol):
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
    ) -> bool: ...

    def published(self, dataset: str) -> list[dict[str, Any]]: ...

    def record_run(
        self, run_id: str, dataset: str, status: str, code: str | None
    ) -> None: ...


class MobilePipeline:
    def __init__(
        self,
        catalog: "MobileCatalog",
        stores: Mapping[str, ObjectStore],
        guard: Callable[[], None],
    ) -> None:
        self.catalog = catalog
        self.stores = stores
        self.guard = guard

    def publish_bronze(self, batch: HealthBatch, start: int) -> bool:
        batch_hash = bronze_identity(batch)
        normalized = rows(batch)
        return self._publish(
            dataset="mobile_health_bronze",
            layer="bronze",
            batch=batch_hash,
            start=start,
            stop=start + 1,
            partition=f"sequence-{start}",
            schema=MOBILE_SCHEMA,
            parents=[],
            build=lambda: (normalized, {"accepted": len(normalized), "invalid": 0}),
        )

    def transform_silver(self) -> int:
        start = 0
        published = 0
        for manifest in self.catalog.published("mobile_health_bronze"):
            obj = next(
                item for item in manifest["objects"] if item["bucket"] == "bronze"
            )

            def build(
                key: str = obj["key"],
            ) -> tuple[list[dict[str, Any]], dict[str, int]]:
                self.guard()
                source_rows = _unpack(self.stores["silver"].get("bronze", key))
                return source_rows, {"accepted": len(source_rows), "invalid": 0}

            published += self._publish(
                dataset="mobile_health_silver",
                layer="silver",
                batch=sha256(
                    f"mobile_health_silver:{manifest['batch']}".encode()
                ).hexdigest(),
                start=start,
                stop=manifest["cursor"],
                partition=manifest["partition"],
                schema=MOBILE_SCHEMA,
                parents=[manifest["batch"]],
                build=build,
            )
            start = manifest["cursor"]
        return published

    def transform_gold(self) -> bool:
        silver = self.catalog.published("mobile_health_silver")
        if not silver:
            return False
        gold = self.catalog.published("mobile_health_gold")
        start = gold[-1]["cursor"] if gold else 0
        stop = silver[-1]["cursor"]
        if start == stop:
            return False

        def build() -> tuple[list[dict[str, Any]], dict[str, int]]:
            current: dict[str, dict[str, Any]] = {}
            tombstones: set[str] = set()
            deleted = 0
            for manifest in silver:
                obj = next(
                    item for item in manifest["objects"] if item["bucket"] == "silver"
                )
                self.guard()
                for row in _unpack(self.stores["gold"].get("silver", obj["key"])):
                    if row["operation"] == "delete":
                        tombstones.add(row["target_logical_id"])
                        deleted += int(
                            current.pop(row["target_logical_id"], None) is not None
                        )
                    elif row["logical_id"] not in tombstones:
                        current[row["logical_id"]] = row
            output = aggregate_mobile(list(current.values()))
            return output, {"accepted": len(current), "deleted": deleted}

        return self._publish(
            dataset="mobile_health_gold",
            layer="gold",
            batch=sha256(
                f"mobile_health_gold:{silver[-1]['batch']}".encode()
            ).hexdigest(),
            start=start,
            stop=stop,
            partition=f"snapshot-{stop}",
            schema=MOBILE_GOLD_SCHEMA,
            parents=[
                manifest["batch"] for manifest in silver if manifest["cursor"] > start
            ],
            build=build,
        )

    def read_gold(self) -> list[dict[str, Any]]:
        """Read only the newest committed snapshot."""

        def read() -> list[dict[str, Any]]:
            snapshots = self.catalog.published("mobile_health_gold")
            if not snapshots:
                return []
            return [
                row
                for obj in snapshots[-1]["objects"]
                for row in _unpack(self.stores["analytics"].get("gold", obj["key"]))
            ]

        return guarded_query(self.guard, read)

    def _publish(
        self,
        *,
        dataset: str,
        layer: str,
        batch: str,
        start: int,
        stop: int,
        partition: str,
        schema: dict[str, str],
        parents: list[str],
        build: Callable[[], tuple[list[dict[str, Any]], dict[str, int]]],
    ) -> bool:
        run_id = str(uuid4())

        def stage(_: int) -> tuple[list[dict[str, Any]], dict[str, int]]:
            output, quality = build()
            self.guard()
            data = parquet(output, schema)
            digest = sha256(data).hexdigest()
            key = f"{dataset}/{partition}/{batch}/{digest}.parquet"
            self.stores[layer].put(layer, key, data)
            objects = [
                {
                    "bucket": layer,
                    "key": key,
                    "sha256": digest,
                    "rows": len(output),
                }
            ]
            return objects, quality

        try:
            changed = self.catalog.publish(
                dataset=dataset,
                layer=layer,
                batch=batch,
                cursor=stop,
                start=start,
                watermark=0,
                schema_version=1,
                schema=schema,
                partition=partition,
                parents=parents,
                stage=stage,
                guard=self.guard,
            )
        except StorageUnavailable as exc:
            self.catalog.record_run(run_id, dataset, "blocked", exc.code)
            raise
        except Exception:
            self.catalog.record_run(run_id, dataset, "failed", "pipeline_failed")
            raise
        self.catalog.record_run(
            run_id, dataset, "published" if changed else "duplicate", None
        )
        return changed
