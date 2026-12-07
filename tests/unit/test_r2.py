import io
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from pydantic import SecretStr

from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.r2 import R2Config, R2ObjectStore
from dataops_ai.resilience import read_state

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
