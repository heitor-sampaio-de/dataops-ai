"""Bounded synthetic Bronze/Silver/Gold processing."""

from collections.abc import Callable, Iterable, Mapping
from hashlib import sha256
from pathlib import Path
from typing import Any
from uuid import uuid4

from dataops_ai.lake.catalog import Catalog, SchemaDrift
from dataops_ai.lake.operations import guarded_query
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.storage import ObjectStore
from dataops_ai.lake.synthetic import KINDS, Sample, samples

SCHEMA = {
    "record_id": "int64",
    "observed_at": "int64",
    "kind": "string",
    "value": "int64",
}
AGG_SCHEMA = {"kind": "string", "sample_count": "int64", "value_sum": "int64"}


def _arrow() -> tuple[Any, Any]:
    import pyarrow as pa  # type: ignore[import-not-found]
    import pyarrow.parquet as pq  # type: ignore[import-not-found]

    return pa, pq


def parquet(rows: list[dict[str, Any]], schema: dict[str, str]) -> bytes:
    pa, pq = _arrow()
    target = pa.BufferOutputStream()
    table = pa.Table.from_pylist(rows, schema=pa.schema(list(schema.items())))
    pq.write_table(table, target, compression="zstd")
    result: bytes = target.getvalue().to_pybytes()
    if len(result) > 64 * 1024 * 1024:
        raise ValueError("Parquet object exceeds the write budget.")
    return result


def _unpack(data: bytes) -> list[dict[str, Any]]:
    pa, pq = _arrow()
    rows: list[dict[str, Any]] = pq.read_table(pa.BufferReader(data)).to_pylist()
    return rows


def aggregate(data: bytes, temp: Path) -> list[dict[str, Any]]:
    import duckdb  # type: ignore[import-not-found]

    pa, pq = _arrow()
    table = pq.read_table(pa.BufferReader(data))
    with duckdb.connect(
        config={
            "memory_limit": "256MB",
            "threads": "2",
            "max_temp_directory_size": "512MB",
        }
    ) as conn:
        conn.execute("SET temp_directory = ?", [str(temp)])
        conn.execute("SET enable_external_access = false")
        conn.register("samples", table)
        return [
            {"kind": kind, "sample_count": count, "value_sum": total}
            for kind, count, total in conn.execute(
                "SELECT kind, count(*), sum(value) FROM samples "
                "GROUP BY kind ORDER BY kind"
            ).fetchall()
        ]


class Pipeline:
    def __init__(
        self,
        catalog: Catalog,
        stores: Mapping[str, ObjectStore],
        guard: Callable[[], None],
        temp: Path,
    ) -> None:
        self.catalog = catalog
        self.stores = stores
        self.guard = guard
        self.temp = temp

    def _write(
        self,
        layer: str,
        start: int,
        stop: int,
        partition: str,
        schema: dict[str, str],
        watermark: int,
        parents: list[str],
        prepare: Callable[
            [int], tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]
        ],
    ) -> bool:
        dataset = f"personal_health_{layer}"
        batch = sha256(f"{dataset}:1:{start}:{stop}".encode()).hexdigest()
        run = str(uuid4())

        def stage(previous: int) -> tuple[list[dict[str, Any]], dict[str, int]]:
            rows, rejected, quality = prepare(previous)
            outputs = [(layer, rows, schema)]
            if rejected:
                outputs.append(("quarantine", rejected, SCHEMA))
            objects = []
            for bucket, partition_rows, output_schema in outputs:
                self.guard()
                data = parquet(partition_rows, output_schema)
                digest = sha256(data).hexdigest()
                key = f"{dataset}/{partition}/{batch}/{digest}.parquet"
                self.stores[bucket].put(bucket, key, data)
                objects.append(
                    {
                        "bucket": bucket,
                        "key": key,
                        "sha256": digest,
                        "rows": len(partition_rows),
                    }
                )
            return objects, quality

        try:
            changed = self.catalog.publish(
                dataset=dataset,
                layer=layer,
                batch=batch,
                cursor=stop,
                start=start,
                watermark=watermark,
                schema_version=1,
                schema=schema,
                partition=partition,
                parents=parents,
                stage=stage,
                guard=self.guard,
            )
        except StorageUnavailable as exc:
            self.catalog.record_run(run, dataset, "blocked", exc.code)
            raise
        except SchemaDrift:
            self.catalog.record_run(run, dataset, "failed", "schema_drift")
            raise
        except Exception:
            self.catalog.record_run(run, dataset, "failed", "pipeline_failed")
            raise
        self.catalog.record_run(
            run, dataset, "published" if changed else "duplicate", None
        )
        return changed

    def ingest(
        self, start: int, stop: int, source: Iterable[Sample] | None = None
    ) -> bool:
        def prepare(
            previous: int,
        ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
            rows: list[dict[str, Any]] = []
            rejected: list[dict[str, Any]] = []
            seen: set[int] = set()
            late = duplicates = invalid = received = 0
            for index, row in enumerate(
                samples(start, stop) if source is None else source
            ):
                received += 1
                if index >= stop - start:
                    raise ValueError("Adapter exceeded the requested batch size.")
                if (
                    set(row) != set(SCHEMA)
                    or type(row.get("record_id")) is not int
                    or type(row.get("observed_at")) is not int
                    or type(row.get("value")) is not int
                    or not isinstance(row.get("kind"), str)
                ):
                    invalid += 1
                    continue
                if (
                    row["kind"] not in KINDS
                    or row["value"] < 0
                    or not start <= row["record_id"] < stop
                ):
                    invalid += 1
                    rejected.append(dict(row))
                elif row["record_id"] in seen:
                    duplicates += 1
                else:
                    seen.add(row["record_id"])
                    late += int(row["observed_at"] < previous)
                    rows.append(dict(row))
            if received != stop - start:
                raise ValueError("Adapter did not supply the complete cursor range.")
            return (
                rows,
                rejected,
                {
                    "accepted": len(rows),
                    "invalid": invalid,
                    "duplicates": duplicates,
                    "late": late,
                },
            )

        if start < 0 or stop <= start or stop - start > 1_000_000:
            raise ValueError("Synthetic batch range is outside the accepted limits.")
        sample = next(samples(stop - 1, stop))
        stamp = sample["observed_at"]
        partition = f"offset-{start}"
        return self._write("bronze", start, stop, partition, SCHEMA, stamp, [], prepare)

    def transform(self, layer: str) -> int:
        if layer not in ("silver", "gold"):
            raise ValueError("Unsupported transformation.")
        parent = "bronze" if layer == "silver" else "silver"
        start = 0
        published = 0
        for manifest in self.catalog.published(f"personal_health_{parent}"):
            obj = next(item for item in manifest["objects"] if item["bucket"] == parent)

            def prepare(
                _: int,
                key: str = obj["key"],
            ) -> tuple[list[dict[str, Any]], list[dict[str, Any]], dict[str, int]]:
                data = self.stores[layer].get(parent, key)
                self.guard()
                rows = (
                    _unpack(data) if layer == "silver" else aggregate(data, self.temp)
                )
                return rows, [], {"accepted": len(rows)}

            published += self._write(
                layer,
                start,
                manifest["cursor"],
                manifest["partition"],
                SCHEMA if layer == "silver" else AGG_SCHEMA,
                0,
                [manifest["batch"]],
                prepare,
            )
            start = manifest["cursor"]
        return published

    def read_gold(self) -> list[dict[str, Any]]:
        def read() -> list[dict[str, Any]]:
            rows = []
            for manifest in self.catalog.published("personal_health_gold"):
                for obj in manifest["objects"]:
                    self.guard()
                    rows.extend(
                        _unpack(self.stores["analytics"].get("gold", obj["key"]))
                    )
            return rows

        return guarded_query(self.guard, read)
