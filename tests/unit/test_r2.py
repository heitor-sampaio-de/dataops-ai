import io
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from dataops_ai.config.settings import Settings
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.r2 import R2Config, R2ObjectStore, configured_store
from dataops_ai.resilience import read_state, transition

exceptions = pytest.importorskip("botocore.exceptions")


class Client:
    def __init__(self) -> None:
        self.objects: dict[tuple[str, str], bytes] = {}
        self.failing = False

    def head_bucket(self, **params: Any) -> None:
        if self.failing:
            raise exceptions.EndpointConnectionError(
                endpoint_url="https://synthetic.invalid"
            )

    def put_object(self, **params: Any) -> None:
        assert "ServerSideEncryption" not in params
        assert "ChecksumSHA256" not in params
        assert params["StorageClass"] == "STANDARD"
        self.objects[(params["Bucket"], params["Key"])] = params["Body"]

    def get_object(self, Bucket: str, Key: str) -> dict[str, object]:
        return {"Body": io.BytesIO(self.objects[(Bucket, Key)])}


def store_for(client: Client, directory: Path) -> R2ObjectStore:
    config = R2Config(
        endpoint="https://" + "0" * 32 + ".r2.cloudflarestorage.com",
        bucket="dataops-ai-sandbox",
        region="auto",
        access=SecretStr("fixture"),
        secret=SecretStr("fixture"),
    )
    return R2ObjectStore(config, client, "qualification/test-namespace", directory)


def test_content_integrity_and_prefix_isolation(tmp_path: Path) -> None:
    client = Client()
    store = store_for(client, tmp_path / "state")
    payload = b"synthetic"
    key = "test/" + sha256(payload).hexdigest() + ".parquet"
    for layer in ("bronze", "silver", "gold", "quarantine"):
        store.put(layer, key, payload)
        assert store.get(layer, key) == payload
    assert len(client.objects) == 4
    with pytest.raises(ValueError):
        store.location("bronze", "../other.parquet")
    loc = store.location("gold", key)
    client.objects[(loc["Bucket"], loc["Key"])] = b"corrupt"
    with pytest.raises(ValueError, match="integrity"):
        store.get("gold", key)


def test_transient_r2_failures_open_persistent_circuit(tmp_path: Path) -> None:
    client = Client()
    client.failing = True
    storage = store_for(client, tmp_path / "state")
    for level in ("SUSPECT", "SUSPECT", "OPEN"):
        with pytest.raises(StorageUnavailable, match="R2_UNAVAILABLE"):
            storage.guard()
        assert read_state(storage.state).circuit == level
    client.failing = False
    with pytest.raises(StorageUnavailable, match="R2_CIRCUIT_OPEN"):
        storage.guard()

def test_missing_r2_credentials_raise_structured_storage_error(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("DATAOPS_R2_STATE_DIR", str(tmp_path.resolve() / "state"))
    settings = Settings(
        lake_enabled=True,
        db_host="127.0.0.1",
        db_port=15432,
        db_name="dataops_r2_qualification",
    )
    with pytest.raises(StorageUnavailable, match="R2_CONFIGURATION_INVALID"):
        configured_store(settings)

def test_r2_honors_installation_maintenance_without_opening_r2_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = tmp_path.resolve()
    monkeypatch.setenv("DATAOPS_RESILIENCE_STATE_DIR", str(root / "installation"))
    monkeypatch.setenv("DATAOPS_R2_STATE_DIR", str(root / "r2"))
    transition("enable", "planned_maintenance")
    with pytest.raises(StorageUnavailable, match="MAINTENANCE_ACTIVE"):
        configured_store(Settings())
    assert not (root / "r2").exists()


def test_r2_download_faults_stay_with_selected_provider(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    client = Client()
    local = tmp_path.resolve() / "rustfs"
    monkeypatch.setenv("DATAOPS_RESILIENCE_STATE_DIR", str(local))
    r2 = store_for(client, tmp_path.resolve() / "r2")

    def denied(**kwargs: object) -> None:
        raise exceptions.ClientError(
            {"ResponseMetadata": {"HTTPStatusCode": 403}},
            "GetObject",
        )

    monkeypatch.setattr(client, "get_object", denied)
    with pytest.raises(StorageUnavailable, match="R2_ACCESS_DENIED"):
        r2.get("bronze", "fixture/synthetic.parquet")
    assert read_state(r2.state).circuit == "OPEN"
    assert read_state(local).circuit == "HEALTHY"
    assert not local.exists()
