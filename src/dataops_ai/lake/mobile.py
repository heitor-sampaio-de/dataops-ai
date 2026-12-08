"""Typed mobile-health adapter reusing immutable objects and catalog publication."""

import json
from collections.abc import Callable, Mapping
from datetime import datetime
from hashlib import sha256
from typing import Any, Protocol
from uuid import uuid4

from dataops_ai.health.contracts import HealthBatch
from dataops_ai.lake.catalog import SchemaDrift
from dataops_ai.lake.encryption import FORMAT, configured_envelope
from dataops_ai.lake.mobile_metrics import domain_rows
from dataops_ai.lake.operations import guarded_query
from dataops_ai.lake.pipeline import _arrow, _unpack, parquet
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.storage import ObjectIntegrityError, ObjectStore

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
    "start_utc": "string",
    "end_utc": "string",
    "unit": "string",
    "stage": "string",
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
    return domain_rows(records)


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
        self.envelope = configured_envelope()
        self.catalog = catalog
        self.stores = stores
        self.guard = guard

    def _read(
        self, role: str, layer: str, key: str, metric: str | None = None
    ) -> list[dict[str, Any]]:
        try:
            payload = self.stores[role].get(layer, key)
        except ObjectIntegrityError:
            code = "CIPHERTEXT_INVALID" if self.envelope else "OBJECT_INTEGRITY_INVALID"
            raise StorageUnavailable(code, "integrity") from None
        if self.envelope is not None:
            context = f"{layer}/{key.rsplit('/', 1)[0]}".encode()
            payload = self.envelope.open(payload, context)
        elif payload.startswith(FORMAT):
            raise StorageUnavailable("ENCRYPTION_KEY_UNAVAILABLE", "encryption")
        if metric is None:
            return _unpack(payload)

        import duckdb

        pa, pq = _arrow()
        with duckdb.connect(
            config={
                "enable_external_access": "false",
                "memory_limit": "256MB",
                "threads": "2",
                "max_temp_directory_size": "0B",
            }
        ) as conn:
            conn.register("gold", pq.read_table(pa.BufferReader(payload)))
            filtered: list[dict[str, Any]] = (
                conn.execute("SELECT * FROM gold WHERE metric_type = ?", [metric])
                .to_arrow_table()
                .to_pylist()
            )
            return filtered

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
                source_rows = self._read("silver", "bronze", key)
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
            deleted = duplicate = received = late = tombstone_events = suppressed = 0
            watermarks: dict[str, int] = {}
            for manifest in silver:
                obj = next(
                    item for item in manifest["objects"] if item["bucket"] == "silver"
                )
                self.guard()
                prior_watermarks = watermarks.copy()
                for row in self._read("gold", "silver", obj["key"]):
                    received += 1
                    if row["operation"] == "delete":
                        tombstone_events += 1
                        tombstones.add(row["target_logical_id"])
                        deleted += int(
                            current.pop(row["target_logical_id"], None) is not None
                        )
                    elif row["logical_id"] in tombstones:
                        suppressed += 1
                    else:
                        observed = int(
                            datetime.fromisoformat(row["end_time"]).timestamp()
                        )
                        metric = row["metric_type"]
                        late += int(observed < prior_watermarks.get(metric, observed))
                        watermarks[metric] = max(
                            observed, watermarks.get(metric, observed)
                        )
                        duplicate += int(row["logical_id"] in current)
                        current[row["logical_id"]] = row
            if (
                received
                != len(current) + deleted + duplicate + tombstone_events + suppressed
            ):
                raise ValueError("Mobile records could not be reconciled.")
            output = aggregate_mobile(list(current.values()))
            return output, {
                "accepted": len(current),
                "deleted": deleted,
                "received": received,
                "tombstone_events": tombstone_events,
                "suppressed": suppressed,
                "duplicates": duplicate,
                "late": late,
                "source_freshness_epoch": max(watermarks.values(), default=0),
                "interval_conflicts": sum(row["stage"] == "conflict" for row in output),
            }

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
            schema_version=2,
            parents=[
                manifest["batch"] for manifest in silver if manifest["cursor"] > start
            ],
            build=build,
        )

    def read_gold(self, metric: str | None = None) -> list[dict[str, Any]]:
        """Read only the newest committed snapshot."""

        def read() -> list[dict[str, Any]]:
            snapshots = self.catalog.published("mobile_health_gold")
            if not snapshots:
                return []
            return [
                row
                for obj in snapshots[-1]["objects"]
                for row in self._read("analytics", "gold", obj["key"], metric)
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
        schema_version: int = 1,
    ) -> bool:
        run_id = str(uuid4())

        def stage(_: int) -> tuple[list[dict[str, Any]], dict[str, int]]:
            encrypted = self.envelope is not None
            snapshots = self.catalog.published(dataset)
            if snapshots and any(
                obj.get("encrypted", False) != encrypted
                for obj in snapshots[-1]["objects"]
            ):
                raise StorageUnavailable("ENCRYPTION_MODE_MISMATCH", "encryption")
            output, quality = build()
            self.guard()
            data = parquet(output, schema)
            prefix = f"{dataset}/{partition}/{batch}"
            if self.envelope is not None:
                data = self.envelope.seal(data, f"{layer}/{prefix}".encode())
            digest = sha256(data).hexdigest()
            key = f"{prefix}/{digest}.parquet"
            self.stores[layer].put(layer, key, data)
            objects = [
                {
                    "bucket": layer,
                    "key": key,
                    "sha256": digest,
                    "rows": len(output),
                    "encrypted": encrypted,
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
                schema_version=schema_version,
                schema=schema,
                partition=partition,
                parents=parents,
                stage=stage,
                guard=self.guard,
            )
        except StorageUnavailable as exc:
            self.catalog.record_run(run_id, dataset, "blocked", exc.code)
            raise
        except SchemaDrift:
            self.catalog.record_run(run_id, dataset, "failed", "schema_drift")
            raise
        except Exception:
            self.catalog.record_run(run_id, dataset, "failed", "pipeline_failed")
            raise
        self.catalog.record_run(
            run_id, dataset, "published" if changed else "duplicate", None
        )
        return changed
