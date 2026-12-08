import io
import json
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from dataops_ai.lake.independent_backup import Destination, local_lease
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.recovery_keys import _CONTEXT, RecoveryKeys
from dataops_ai.resilience import read_state, transition


class SyntheticKMS:
    def __init__(self) -> None:
        self.key = AESGCM(AESGCM.generate_key(bit_length=256))
        self.index = 0

    def encrypt(self, **params: Any) -> dict[str, bytes]:
        assert params["EncryptionContext"] == _CONTEXT
        self.index += 1
        nonce = self.index.to_bytes(12)
        return {
            "CiphertextBlob": nonce
            + self.key.encrypt(nonce, params["Plaintext"], b"fixture")
        }

    def decrypt(self, **params: Any) -> dict[str, bytes]:
        assert params["EncryptionContext"] == _CONTEXT
        blob = params["CiphertextBlob"]
        return {"Plaintext": self.key.decrypt(blob[:12], blob[12:], b"fixture")}


class SyntheticS3:
    failure: Exception | None = None
    calls = 0

    def put_object(self, **params: Any) -> dict[str, str]:
        self.calls += 1
        if self.failure:
            raise self.failure
        assert params["IfNoneMatch"] == "*"
        return {"VersionId": "one", "ChecksumSHA256": params["ChecksumSHA256"]}


def test_inventory_recovers_with_separate_bootstrap() -> None:
    keys = RecoveryKeys(SyntheticKMS(), "synthetic-key")
    document = keys.seal_inventory("snapshot", {"state": "complete"}, {1: b"1" * 32})
    assert b"complete" not in document
    restored, versions = keys.open_inventory("snapshot", document)
    assert restored == {"state": "complete"} and versions == {1: b"1" * 32}
    with pytest.raises(StorageUnavailable, match="RECOVERY_INVENTORY_INVALID"):
        keys.open_inventory("different", document)
    tampered = json.loads(document)
    tampered["ciphertext"] = tampered["ciphertext"][:-4] + "AAAA"
    with pytest.raises(StorageUnavailable, match="RECOVERY_INVENTORY_INVALID"):
        keys.open_inventory("snapshot", json.dumps(tampered).encode())


def test_backup_circuit_isolated_after_repeated_destination_timeout(
    tmp_path: Path,
) -> None:
    client = SyntheticS3()
    state = tmp_path.resolve() / "aws"
    dest = Destination(client, RecoveryKeys(SyntheticKMS(), "synthetic-key"), state)
    client.failure = ReadTimeoutError(endpoint_url="https://synthetic.invalid")
    for _ in range(3):
        with pytest.raises(StorageUnavailable, match="BACKUP_DESTINATION_UNAVAILABLE"):
            dest.put("snapshot", b"fixture")
    assert read_state(state).circuit == "OPEN"
    with pytest.raises(StorageUnavailable, match="BACKUP_DESTINATION_CIRCUIT_OPEN"):
        dest.put("snapshot", b"fixture")
    assert client.calls == 3
    attempt = transition("recovering", "recovery_validation", state)
    transition(
        "reopen",
        "recovery_validation",
        state,
        observed_at=attempt.history[-1].timestamp,
    )
    client.failure = None
    assert dest.put("snapshot", b"fixture")["sha256"] == sha256(b"fixture").hexdigest()


@pytest.mark.parametrize(
    ("status", "failure"),
    [
        (403, "BACKUP_DESTINATION_DENIED"),
        (412, "BACKUP_RECEIPT_REQUIRED"),
        (429, "BACKUP_DESTINATION_UNAVAILABLE"),
    ],
)
def test_destination_rejects_failed_receipts(
    tmp_path: Path, status: int, failure: str
) -> None:
    client = SyntheticS3()
    client.failure = ClientError(
        {"ResponseMetadata": {"HTTPStatusCode": status}},
        "PutObject",
    )
    dest = Destination(
        client, RecoveryKeys(SyntheticKMS(), "synthetic-key"), tmp_path / "aws"
    )
    with pytest.raises(StorageUnavailable, match=failure):
        dest.put("snapshot", io.BytesIO(b"fixture").getvalue())
    assert dest.bytes_written == 0 and dest.object_count == 0


def test_concurrent_local_backup_is_rejected(tmp_path: Path) -> None:
    directory = tmp_path.resolve()
    directory.chmod(0o700)
    with local_lease(directory):
        with pytest.raises(StorageUnavailable, match="BACKUP_CONCURRENT_RUN"):
            with local_lease(directory):
                pytest.fail("second backup obtained the lease")


@pytest.mark.parametrize(
    ("point", "code"),
    [
        ("nvme", "volume_unavailable"),
        ("provider", "RUSTFS_UNAVAILABLE"),
        ("missing", "RUSTFS_OBJECT_UNAVAILABLE"),
        ("checksum", "BACKUP_SOURCE_CHECKSUM_INVALID"),
        ("dump", "BACKUP_DATABASE_DUMP_FAILED"),
        ("upload", "BACKUP_DESTINATION_UNAVAILABLE"),
    ],
)
def test_failed_snapshot_preserves_committed_inventory(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, point: str, code: str
) -> None:
    from contextlib import nullcontext

    from dataops_ai.config.settings import Settings
    from dataops_ai.lake import independent_backup as pipeline

    class EmptyBatches:
        def scalars(self) -> list[object]:
            return []

    class Connection:
        def execution_options(self, **options: object) -> "Connection":
            return self

        def execute(self, query: object) -> Any:
            return nullcontext(EmptyBatches())

    class Engine:
        def begin(self) -> Any:
            return nullcontext(Connection())

        def dispose(self) -> None:
            pass

    class Store:
        def get(self, layer: str, key: str) -> bytes:
            if point == "missing":
                raise StorageUnavailable(code, "rustfs")
            return b"fixture"

    def storage(settings: Settings) -> None:
        if point in {"nvme", "provider"}:
            raise StorageUnavailable(code, "rustfs")

    def dump(settings: Settings, snapshot: str) -> Any:
        yield b"first fixture chunk"
        if point == "dump":
            raise StorageUnavailable(code, "backup")

    root = tmp_path.resolve()
    root.chmod(0o700)
    receipt = root / "latest.json"
    previous = {
        "source": f"{'a' * 32}/rustfs/dataops_backup_qualification",
        "objects": {},
        "receipt": {"key": "previous", "version": "one"},
        "mode": "full",
    }
    receipt.write_text(json.dumps(previous))
    receipt.chmod(0o600)
    monkeypatch.setenv("DATAOPS_LAKE_BACKEND", "rustfs")
    monkeypatch.setenv("DATAOPS_BACKUP_NAMESPACE", "a" * 32)
    monkeypatch.setattr(pipeline, "require_storage", storage)
    monkeypatch.setattr(pipeline, "_store", lambda _: Store())
    monkeypatch.setattr(pipeline, "create_engine", lambda *args, **kwargs: Engine())
    metadata = [
        {"bucket": "gold", "key": "fixture", "sha256": sha256(b"fixture").hexdigest()}
    ]
    if point == "checksum":
        metadata[0]["sha256"] = "invalid"
    monkeypatch.setattr(
        pipeline, "_connection_metadata", lambda _: ("transaction", "0008", metadata)
    )
    monkeypatch.setattr(pipeline, "database_dump", dump)
    client = SyntheticS3()
    if point == "upload":
        client.failure = ReadTimeoutError(endpoint_url="https://synthetic.invalid")
    dest = Destination(
        client, RecoveryKeys(SyntheticKMS(), "synthetic-key"), root / "aws"
    )
    config = Settings(
        db_host="127.0.0.1",
        db_port=15432,
        db_name="dataops_backup_qualification",
        lake_enabled=True,
        health_synthetic_only=True,
    )
    with pytest.raises(StorageUnavailable, match=code):
        pipeline.backup(config, "failure", "incremental", root, dest)
    assert json.loads(receipt.read_text()) == previous
    assert list(root.glob("*.json")) == [receipt]


def test_expired_writer_credentials_open_circuit(tmp_path: Path) -> None:
    client = SyntheticS3()
    client.failure = ClientError(
        {
            "Error": {"Code": "ExpiredToken"},
            "ResponseMetadata": {"HTTPStatusCode": 400},
        },
        "PutObject",
    )
    state = tmp_path / "aws"
    dest = Destination(client, RecoveryKeys(SyntheticKMS(), "synthetic-key"), state)
    with pytest.raises(StorageUnavailable, match="BACKUP_DESTINATION_DENIED"):
        dest.put("snapshot", b"fixture")
    assert read_state(state).circuit == "OPEN"
