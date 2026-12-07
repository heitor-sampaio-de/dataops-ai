"""PostgreSQL publication ledger for the synthetic lake."""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    MetaData,
    String,
    Table,
    UniqueConstraint,
    insert,
    select,
    update,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.dialects.postgresql import insert as upsert
from sqlalchemy.engine import Engine

metadata = MetaData()

datasets = Table(
    "lake_datasets",
    metadata,
    Column("name", String(64), primary_key=True),
    Column("layer", String(16), nullable=False),
    Column("fresh_at", DateTime(timezone=True)),
)
schemas = Table(
    "lake_schemas",
    metadata,
    Column("dataset", ForeignKey("lake_datasets.name"), primary_key=True),
    Column("version", Integer, primary_key=True),
    Column("definition", JSONB, nullable=False),
)
checkpoints = Table(
    "lake_checkpoints",
    metadata,
    Column("dataset", ForeignKey("lake_datasets.name"), primary_key=True),
    Column("cursor", BigInteger, nullable=False),
    Column("watermark", BigInteger, nullable=False),
)
manifests = Table(
    "lake_manifests",
    metadata,
    Column("dataset", ForeignKey("lake_datasets.name"), primary_key=True),
    Column("batch", String(64), primary_key=True),
    Column("schema_version", Integer, nullable=False),
    Column("partition", String(32), nullable=False),
    Column("objects", JSONB, nullable=False),
    Column("quality", JSONB, nullable=False),
    Column("parents", JSONB, nullable=False),
    Column("published_at", DateTime(timezone=True), nullable=False),
    Column("cursor", BigInteger, nullable=False),
    UniqueConstraint("dataset", "cursor"),
)
runs = Table(
    "lake_runs",
    metadata,
    Column("id", String(36), primary_key=True),
    Column("dataset", String(64), nullable=False),
    Column("status", String(24), nullable=False),
    Column("code", String(64)),
    Column("recorded_at", DateTime(timezone=True), nullable=False),
)


class SchemaDrift(ValueError):
    """A published schema version cannot be redefined."""


class Catalog:
    def __init__(
        self,
        engine: Engine,
        *,
        storage_provider: str = "rustfs",
        storage_namespace: str | None = None,
    ) -> None:
        self.engine = engine
        self.storage_provider = storage_provider
        self.storage_namespace = storage_namespace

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
        guard()
        now = datetime.now(UTC)
        with self.engine.begin() as conn:
            conn.execute(
                upsert(datasets)
                .values(name=dataset, layer=layer)
                .on_conflict_do_nothing()
            )
            conn.execute(
                upsert(checkpoints)
                .values(dataset=dataset, cursor=0, watermark=0)
                .on_conflict_do_nothing()
            )
            checkpoint = conn.execute(
                select(checkpoints)
                .where(checkpoints.c.dataset == dataset)
                .with_for_update()
            ).one()
            existing = conn.execute(
                select(manifests.c.batch).where(
                    manifests.c.dataset == dataset, manifests.c.batch == batch
                )
            ).scalar_one_or_none()
            if existing is not None:
                return False
            if start != checkpoint.cursor or cursor <= start:
                raise ValueError(
                    "Input cursor does not extend the committed checkpoint."
                )
            conn.execute(
                upsert(schemas)
                .values(dataset=dataset, version=schema_version, definition=schema)
                .on_conflict_do_nothing()
            )
            definition: dict[str, str] = conn.execute(
                select(schemas.c.definition).where(
                    schemas.c.dataset == dataset, schemas.c.version == schema_version
                )
            ).scalar_one()
            if definition != schema:
                raise SchemaDrift("Schema drift requires a new schema version.")
            guard()
            objects, quality = stage(checkpoint.watermark)
            conn.execute(
                insert(manifests).values(
                    dataset=dataset,
                    batch=batch,
                    cursor=cursor,
                    schema_version=schema_version,
                    partition=partition,
                    parents=parents,
                    objects=[
                        {
                            **item,
                            "storage_provider": self.storage_provider,
                            "storage_namespace": self.storage_namespace,
                        }
                        for item in objects
                    ],
                    quality=quality,
                    published_at=now,
                )
            )
            conn.execute(
                update(checkpoints)
                .where(checkpoints.c.dataset == dataset)
                .values(
                    cursor=cursor,
                    watermark=max(watermark, checkpoint.watermark),
                )
            )
            conn.execute(
                update(datasets).where(datasets.c.name == dataset).values(fresh_at=now)
            )
            guard()
        return True

    def published(self, dataset: str) -> list[dict[str, Any]]:
        with self.engine.connect() as conn:
            published = [
                dict(row)
                for row in conn.execute(
                    select(manifests)
                    .where(manifests.c.dataset == dataset)
                    .order_by(manifests.c.cursor)
                ).mappings()
            ]

        for manifest in published:
            for obj in manifest["objects"]:
                if (
                    obj.get("storage_provider", "rustfs") != self.storage_provider
                    or obj.get("storage_namespace") != self.storage_namespace
                ):
                    raise ValueError(
                        "Manifest storage provider or namespace does not match."
                    )
        return published

    def record_run(
        self, run_id: str, dataset: str, status: str, code: str | None
    ) -> None:
        with self.engine.begin() as conn:
            conn.execute(
                insert(runs).values(
                    id=run_id,
                    dataset=dataset,
                    status=status,
                    code=code,
                    recorded_at=datetime.now(UTC),
                )
            )

    def unreferenced(self, bucket: str, keys: set[str]) -> list[str]:
        """Identify candidates for operator review; never delete staged objects."""
        with self.engine.connect() as conn:
            collections: list[list[dict[str, Any]]] = list(
                conn.execute(select(manifests.c.objects)).scalars()
            )
            published_keys = {
                obj["key"]
                for objects in collections
                for obj in objects
                if obj["bucket"] == bucket
            }
        return sorted(keys - published_keys)
