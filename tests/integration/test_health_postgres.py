import json
import os
from datetime import UTC, datetime, timedelta
from pathlib import Path
from secrets import token_hex
from uuid import UUID, uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import create_engine, update

from apps.api.dependencies.limits import Window
from apps.api.main import create_app
from apps.api.routes import health_ingestion
from dataops_ai.config.settings import Settings
from dataops_ai.db.models import HealthDevice
from dataops_ai.health.contracts import HealthBatch, payload_sha256
from dataops_ai.lake.catalog import Catalog
from dataops_ai.lake.mobile import MobilePipeline
from dataops_ai.lake.preflight import StorageUnavailable

PEPPER = token_hex(32)
OPERATOR = {"Authorization": f"Bearer {token_hex(32)}"}
FIXTURE = Path(__file__).parents[1] / "fixtures" / "health" / "quantity_v1.json"
HALO_FIXTURE = FIXTURE.with_name("halo_v11.json")

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(
        os.getenv("DATAOPS_TEST_POSTGRES") != "1",
        reason="Requires a migrated disposable PostgreSQL database",
    ),
]


@pytest.fixture(autouse=True)
def isolated_enrollment_window(monkeypatch: pytest.MonkeyPatch) -> None:
    configured = health_ingestion.enrollment_attempts
    monkeypatch.setattr(
        health_ingestion,
        "enrollment_attempts",
        Window(configured.limit, configured.seconds),
    )


def settings() -> Settings:
    return Settings(
        api_auth_enabled=True,
        api_token=SecretStr(OPERATOR["Authorization"].removeprefix("Bearer ")),
        health_ingestion_enabled=True,
        lake_enabled=True,
        health_credential_pepper=SecretStr(PEPPER),
        ollama_model="",
    )


def enroll(client: TestClient, name: str) -> tuple[str, str]:
    code = client.post("/api/v1/health/enrollment-codes", headers=OPERATOR).json()[
        "enrollment_code"
    ]
    response = client.post(
        "/api/v1/health/devices/enroll",
        json={"enrollment_code": code, "display_name": name, "synthetic": True},
    )
    assert response.status_code == 201
    replay = client.post(
        "/api/v1/health/devices/enroll",
        json={"enrollment_code": code, "display_name": name, "synthetic": True},
    )
    assert replay.status_code == 401
    return response.json()["device_id"], response.json()["device_token"]


def batch(
    device_id: str, batch_id: str = "postgres-batch-001", fixture: Path = FIXTURE
) -> HealthBatch:
    with fixture.open(encoding="utf-8") as source:
        payload = json.load(source)
    payload["batch_id"] = batch_id
    payload["device_id"] = device_id
    for record in payload["records"]:
        record["device_id"] = device_id
    return HealthBatch.model_validate(payload)


def test_mobile_halo_fixture_capabilities_and_replay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    contract = HealthBatch.model_validate_json(HALO_FIXTURE.read_text(encoding="utf-8"))
    assert payload_sha256(contract) == (
        "5bb85dff96f76d11463301ef2204c3d95c138bd714653b10f408d50fa5d3628d"
    )
    monkeypatch.setattr("dataops_ai.health.service.require_storage", lambda _: None)
    with TestClient(create_app(settings()), base_url="http://127.0.0.1") as client:
        device_id, token = enroll(client, "Synthetic mobile HALO fixture")
        body = batch(device_id, contract.batch_id, HALO_FIXTURE)
        auth = {"Authorization": f"Bearer {token}"}
        capabilities = client.get("/api/v1/health/capabilities", headers=auth)
        assert capabilities.status_code == 200
        assert set(capabilities.json()["schema_versions"]) == {"1.0", "1.1"}
        assert capabilities.json()["synthetic_only"] is True
        assert capabilities.json()["real_healthkit_enabled"] is False
        headers = {
            **auth,
            "Content-Type": "application/json",
            "Idempotency-Key": body.batch_id,
            "X-Payload-SHA256": payload_sha256(body),
        }
        wire = body.model_dump_json(exclude_none=True)
        accepted = client.post("/api/v1/health/batches", content=wire, headers=headers)
        replay = client.post("/api/v1/health/batches", content=wire, headers=headers)
        assert (accepted.status_code, replay.status_code) == (201, 200)
        assert accepted.json()["record_count"] == 21
        assert replay.json() == {**accepted.json(), "duplicate": True}


def test_device_enrollment_idempotency_scope_and_revocation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("dataops_ai.health.service.require_storage", lambda _: None)
    app = create_app(settings())
    with TestClient(app, base_url="http://127.0.0.1") as client:
        first_id, first_token = enroll(client, "First synthetic device")
        first = batch(first_id)
        headers = {
            "Authorization": f"Bearer {first_token}",
            "Idempotency-Key": first.batch_id,
            "X-Payload-SHA256": payload_sha256(first),
        }

        def unavailable(_: Settings) -> None:
            raise StorageUnavailable("volume_identity_mismatch", "external")

        with monkeypatch.context() as fault:
            fault.setattr("dataops_ai.health.service.require_storage", unavailable)
            blocked = client.post(
                "/api/v1/health/batches",
                content=first.model_dump_json(exclude_none=True),
                headers={**headers, "Content-Type": "application/json"},
            )
            assert blocked.status_code == 503
            assert blocked.json()["detail"]["code"] == "volume_identity_mismatch"

        accepted = client.post(
            "/api/v1/health/batches",
            content=first.model_dump_json(exclude_none=True),
            headers={**headers, "Content-Type": "application/json"},
        )
        assert accepted.status_code == 201
        assert accepted.json()["status"] == "accepted"
        assert accepted.json()["duplicate"] is False

        duplicate = client.post(
            "/api/v1/health/batches",
            content=first.model_dump_json(exclude_none=True),
            headers={**headers, "Content-Type": "application/json"},
        )
        assert duplicate.status_code == 200
        assert duplicate.json()["duplicate"] is True
        assert duplicate.json()["correlation_id"] == accepted.json()["correlation_id"]
        metrics = client.get("/v1/agent/analytics/operations", headers=OPERATOR)
        assert metrics.status_code == 200
        assert metrics.json()["records_by_status"]["accepted"] >= 1
        assert metrics.json()["replay_rate"] > 0
        assert metrics.json()["quarantined_batch_rate"] == 0
        assert client.get("/v1/agent/analytics/operations").status_code == 401

        conflict = batch(first_id)
        conflict_payload = conflict.model_dump(mode="json", exclude_none=True)
        conflict_payload["records"][0]["value"] = 73.0
        changed = HealthBatch.model_validate(conflict_payload)
        response = client.post(
            "/api/v1/health/batches",
            content=changed.model_dump_json(exclude_none=True),
            headers={
                **headers,
                "X-Payload-SHA256": payload_sha256(changed),
                "Content-Type": "application/json",
            },
        )
        assert response.status_code == 409

        _, second_token = enroll(client, "Second synthetic device")
        cross_device = client.get(
            f"/api/v1/health/batches/{first.batch_id}",
            headers={"Authorization": f"Bearer {second_token}"},
        )
        assert cross_device.status_code == 404

        rotated = client.post(
            "/api/v1/health/devices/rotate",
            json={"device_id": first_id},
            headers=OPERATOR,
        )
        assert rotated.status_code == 200
        assert (
            client.get(
                "/api/v1/health/capabilities",
                headers={"Authorization": f"Bearer {first_token}"},
            ).status_code
            == 401
        )
        first_token = rotated.json()["device_token"]

        assert (
            client.post(
                "/api/v1/health/devices/revoke",
                json={"device_id": first_id},
                headers=OPERATOR,
            ).status_code
            == 204
        )
        revoked = client.get(
            "/api/v1/health/capabilities",
            headers={"Authorization": f"Bearer {first_token}"},
        )
        assert revoked.status_code == 401


def test_expired_device_rejects_upload_until_operator_rotation(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    monkeypatch.setattr("dataops_ai.health.service.require_storage", lambda _: None)
    config = settings()
    database = create_engine(config.database_url, hide_parameters=True)
    try:
        with TestClient(create_app(config), base_url="http://127.0.0.1") as client:
            device_id, expired = enroll(client, "Synthetic credential lifecycle")
            device = UUID(device_id)
            with database.begin() as connection:
                connection.execute(
                    update(HealthDevice)
                    .where(HealthDevice.id == device)
                    .values(
                        credential_expires_at=datetime.now(UTC) - timedelta(seconds=1)
                    )
                )
            body = batch(device_id, "offline-before-rotation", HALO_FIXTURE)
            payload = body.model_dump_json(exclude_none=True)
            headers = {
                "Content-Type": "application/json",
                "Idempotency-Key": body.batch_id,
                "X-Payload-SHA256": payload_sha256(body),
            }
            unauthorized = {"Authorization": f"Bearer {expired}"}
            rejected = client.post(
                "/api/v1/health/batches",
                content=payload,
                headers={**headers, **unauthorized},
            )
            assert rejected.status_code == 401
            rotation = client.post(
                "/api/v1/health/devices/rotate",
                json={"device_id": device_id},
                headers=OPERATOR,
            )
            assert rotation.status_code == 200
            current = rotation.json()
            authorized = {"Authorization": f"Bearer {current['device_token']}"}
            capabilities = client.get("/api/v1/health/capabilities", headers=authorized)
            assert capabilities.status_code == 200
            assert datetime.fromisoformat(
                capabilities.json()["credential_expires_at"]
            ) == (datetime.fromisoformat(current["credential_expires_at"]))
            assert (
                client.post(
                    "/api/v1/health/devices/rotate",
                    json={"device_id": device_id},
                    headers=authorized,
                ).status_code
                == 401
            )
            assert (
                client.post(
                    "/api/v1/health/batches",
                    content=payload,
                    headers={**headers, **authorized},
                ).status_code
                == 201
            )
            assert (
                client.post(
                    "/api/v1/health/devices/revoke",
                    json={"device_id": device_id},
                    headers=OPERATOR,
                ).status_code
                == 204
            )
            assert (
                client.post(
                    "/api/v1/health/batches",
                    content=payload,
                    headers={**headers, **authorized},
                ).status_code
                == 401
            )
            assert (
                expired not in caplog.text
                and current["device_token"] not in caplog.text
            )
            assert payload not in caplog.text
    finally:
        database.dispose()


def test_mobile_catalog_hides_interrupted_publication_and_recovers() -> None:
    pytest.importorskip("pyarrow")
    engine = create_engine(settings().database_url, hide_parameters=True)
    catalog = Catalog(engine)
    available = True
    objects: dict[tuple[str, str], bytes] = {}

    def guard() -> None:
        if not available:
            raise StorageUnavailable("volume_identity_mismatch", "external")

    class FaultStore:
        fail_after_upload = True
        fail_after_read = False

        def put(self, bucket: str, key: str, data: bytes) -> None:
            nonlocal available
            objects[(bucket, key)] = data
            if self.fail_after_upload:
                available = False

        def get(self, bucket: str, key: str) -> bytes:
            nonlocal available
            if self.fail_after_read:
                available = False
            return objects[(bucket, key)]

    store = FaultStore()
    pipeline = MobilePipeline(
        catalog, dict.fromkeys(("bronze", "silver", "gold", "analytics"), store), guard
    )
    candidate = batch(str(uuid4()), str(uuid4()))
    try:
        before = catalog.published("mobile_health_bronze")
        cursor = before[-1]["cursor"] if before else 0
        with pytest.raises(StorageUnavailable, match="volume_identity_mismatch"):
            pipeline.publish_bronze(candidate, cursor)
        assert objects
        assert catalog.published("mobile_health_bronze") == before
        config = settings().model_copy(
            update={"memory_enabled": True, "memory_environment": f"test-{uuid4().hex}"}
        )
        with TestClient(create_app(config), base_url="http://127.0.0.1") as client:
            inquiry = {
                "query": "Why did publication fail?",
                "dag_id": "mobile_health_ingestion",
            }
            first_report = client.post(
                "/v1/investigations", json=inquiry, headers=OPERATOR
            )
            assert first_report.status_code == 201
            assert first_report.json()["root_cause"] == "STORAGE_UNAVAILABLE"
            assert "synthetic-sample-001" not in first_report.text
            with pytest.raises(StorageUnavailable, match="volume_identity_mismatch"):
                pipeline.publish_bronze(candidate, cursor)
            second_report = client.post(
                "/v1/investigations", json=inquiry, headers=OPERATOR
            )
            assert second_report.status_code == 201
            assert second_report.json()["historical_incidents"]
        available = True
        store.fail_after_upload = False
        assert pipeline.publish_bronze(candidate, cursor)
        assert not pipeline.publish_bronze(candidate, cursor)
        assert len(catalog.published("mobile_health_bronze")) == len(before) + 1
        # Only this disposable test supplies the object store.
        if not before:
            assert pipeline.transform_silver() == 1
            assert pipeline.transform_gold()
            assert (
                catalog.published("mobile_health_gold")[-1]["quality"]["accepted"] == 1
            )
            store.fail_after_read = True
            with pytest.raises(StorageUnavailable, match="volume_identity_mismatch"):
                pipeline.read_gold()
            available = True
            store.fail_after_read = False
            [result] = pipeline.read_gold()
            assert result["metric_type"] == "heart_rate"
            assert result["sample_count"] == 1
            assert result["value_sum"] == 72.0
            assert result["unit"] == "count/min"
    finally:
        engine.dispose()


def test_encrypted_batch_acknowledgment(monkeypatch: pytest.MonkeyPatch) -> None:
    from sqlalchemy import select

    from dataops_ai.db.models import HealthBatchRecord
    from dataops_ai.health.payload import read_batch
    from dataops_ai.lake import encryption

    monkeypatch.setattr("dataops_ai.health.service.require_storage", lambda _: None)
    monkeypatch.setenv("DATAOPS_LAKE_ENCRYPTION_KEY_VERSION", "1")
    monkeypatch.setattr(encryption, "dataset_key", lambda _: b"a" * 32)
    with TestClient(create_app(settings()), base_url="http://127.0.0.1") as client:
        device, token = enroll(client, "Synthetic encrypted fixture")
        sample = batch(device, f"encrypted-{uuid4().hex}")
        headers = {
            "Authorization": f"Bearer {token}",
            "Idempotency-Key": sample.batch_id,
            "X-Payload-SHA256": payload_sha256(sample),
            "Content-Type": "application/json",
        }
        for expected in (201, 200):
            result = client.post(
                "/api/v1/health/batches",
                headers=headers,
                content=sample.model_dump_json(exclude_none=True),
            )
            assert result.status_code == expected
    engine = create_engine(settings().database_url, hide_parameters=True)
    try:
        with engine.connect() as connection:
            saved = connection.scalar(
                select(HealthBatchRecord.payload).where(
                    HealthBatchRecord.batch_id == sample.batch_id,
                )
            )
            assert saved is not None and set(saved) == {"encrypted"}
            assert read_batch(saved, device, sample.batch_id) == sample
    finally:
        engine.dispose()
