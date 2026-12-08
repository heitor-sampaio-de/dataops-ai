"""Disposable live R2 publication, network fault and schema qualification."""

import asyncio
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from uuid import uuid4

from sqlalchemy import create_engine, func, select

from dataops_ai.config.settings import Settings
from dataops_ai.db.models import MemoryIncident, MemoryOccurrence
from dataops_ai.db.session import create_engine as create_async_engine
from dataops_ai.investigations.store import InvestigationStore
from dataops_ai.lake.catalog import Catalog, SchemaDrift, checkpoints, manifests, runs
from dataops_ai.lake.pipeline import Pipeline, parquet
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.r2 import (
    R2Config,
    R2ObjectStore,
    bind_catalog,
    qualification_state,
)
from dataops_ai.lake.rca import report
from dataops_ai.lake.tools import LakeEvidence
from dataops_ai.resilience import read_state


async def save_failure(settings: Settings, run_id: str) -> None:
    result = report(
        "personal_health_ingestion",
        uuid4(),
        LakeEvidence(
            storage="R2_UNAVAILABLE",
            status="blocked",
            run_id=run_id,
            failure_code="R2_UNAVAILABLE",
        ),
    )
    assert result.root_cause == "STORAGE_UNAVAILABLE"
    engine = create_async_engine(settings)
    try:
        await InvestigationStore(engine).save(result, None, settings)
    finally:
        await engine.dispose()


def qualify() -> None:
    from botocore.exceptions import EndpointConnectionError

    settings = Settings()
    state = qualification_state(settings)
    config = R2Config.load()
    client = config.client()
    store = R2ObjectStore(config, client, "qualification/" + uuid4().hex, state)
    engine = create_engine(settings.database_url, hide_parameters=True)
    try:
        with engine.connect() as conn:
            assert conn.scalar(select(func.count()).select_from(manifests)) == 0
        bind_catalog(engine, store.namespace)
        try:
            bind_catalog(engine, "qualification/wrong-namespace")
        except ValueError:
            pass
        else:
            raise AssertionError("Catalog accepted a second namespace.")
        catalog = Catalog(
            engine, storage_provider="r2", storage_namespace=store.namespace
        )
        with TemporaryDirectory(dir=state.parent) as scratch:
            pipeline = Pipeline(
                catalog,
                dict.fromkeys(("bronze", "quarantine"), store),
                store.guard,
                Path(scratch),
            )
            assert pipeline.ingest(0, 1000)
            original_put = store.put
            real_head = client.head_bucket

            def interrupt_publication() -> None:
                staged = False

                def put(bucket: str, key: str, data: bytes) -> None:
                    nonlocal staged
                    original_put(bucket, key, data)
                    staged = True

                def head(**kwargs: str) -> object:
                    if staged:
                        raise EndpointConnectionError(endpoint_url=config.endpoint)
                    return real_head(**kwargs)

                with (
                    patch.object(store, "put", put),
                    patch.object(client, "head_bucket", head),
                ):
                    try:
                        pipeline.ingest(1000, 1001)
                    except StorageUnavailable as error:
                        assert error.code == "R2_UNAVAILABLE" and staged
                    else:
                        raise AssertionError(
                            "Interrupted publication unexpectedly committed."
                        )

            for _ in range(2):
                interrupt_publication()
                with engine.connect() as conn:
                    assert conn.scalar(select(checkpoints.c.cursor)) == 1000
                    assert conn.scalar(select(func.count()).select_from(manifests)) == 1
                    run_id: str = conn.execute(
                        select(runs.c.id)
                        .where(runs.c.status == "blocked")
                        .order_by(runs.c.recorded_at.desc())
                        .limit(1)
                    ).scalar_one()
                asyncio.run(save_failure(settings, run_id))
                store.guard()
            with engine.connect() as conn:
                assert (
                    conn.scalar(select(func.count()).select_from(MemoryIncident)) == 1
                )
                assert (
                    conn.scalar(select(func.count()).select_from(MemoryOccurrence)) == 2
                )
            print("Two staged writes rolled back; one incident, two occurrences.")
            with patch.object(
                client,
                "head_bucket",
                side_effect=EndpointConnectionError(endpoint_url=config.endpoint),
            ):
                for level in ("SUSPECT", "SUSPECT", "OPEN"):
                    try:
                        store.guard()
                    except StorageUnavailable as error:
                        assert error.code == "R2_UNAVAILABLE"
                    assert read_state(state).circuit == level
            try:
                store.guard()
            except StorageUnavailable as error:
                assert error.code == "R2_CIRCUIT_OPEN"
            else:
                raise AssertionError("An open circuit automatically re-opened.")
            store.recover()
            assert pipeline.ingest(1000, 1001)
            assert not pipeline.ingest(1000, 1001)
            print("Persistent OPEN, explicit recovery and idempotent replay passed.")

        def versioned(version: int, cursor: int, schema: dict[str, str]) -> bool:
            row = {name: cursor for name in schema}
            payload = parquet([row], schema)
            digest = sha256(payload).hexdigest()
            key = f"schema-fixture/{cursor}/{digest}.parquet"

            def write(_: int) -> tuple[list[dict[str, str | int]], dict[str, int]]:
                store.put("bronze", key, payload)
                assert store.get("bronze", key) == payload
                return [
                    {"bucket": "bronze", "key": key, "sha256": digest, "rows": 1}
                ], {"accepted": 1}

            return catalog.publish(
                dataset="r2_schema_fixture",
                layer="bronze",
                batch=str(cursor),
                cursor=cursor,
                start=cursor - 1,
                watermark=0,
                schema_version=version,
                schema=schema,
                partition=f"offset-{cursor - 1}",
                parents=[],
                stage=write,
                guard=store.guard,
            )

        assert versioned(1, 1, {"value": "int64"})
        try:
            versioned(1, 2, {"value": "int64", "new_field": "int64"})
        except SchemaDrift:
            pass
        else:
            raise AssertionError("An existing schema version was redefined.")
        assert versioned(2, 2, {"value": "int64", "new_field": "int64"})
        assert [
            m["schema_version"] for m in catalog.published("r2_schema_fixture")
        ] == [1, 2]
        print(
            "Schema redefinition rejected; version 2 published and checksum verified."
        )
    finally:
        engine.dispose()


def main() -> int:
    from botocore.exceptions import BotoCoreError, ClientError
    from sqlalchemy.exc import SQLAlchemyError

    try:
        qualify()
    except (
        AssertionError,
        BotoCoreError,
        ClientError,
        OSError,
        SQLAlchemyError,
        StorageUnavailable,
        ValueError,
    ) as exc:
        print("Fault qualification did not pass:", type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
