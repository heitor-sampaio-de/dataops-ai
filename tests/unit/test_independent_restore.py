import io
from hashlib import sha256
from pathlib import Path
from typing import Any

import pytest
from botocore.exceptions import ClientError, ReadTimeoutError

from dataops_ai.lake.independent_backup import KEY
from dataops_ai.lake.independent_restore import RecoveryReader
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.recovery_keys import RecoveryKeys

PATH = "snapshots/backup/" + "a" * 64 + "/inventory.json"
DATA = b"synthetic ciphertext"
VERSION = "version-1"


class S3Fixture:
    objects: list[dict[str, str]]
    failure: Exception | None = None
    read_version = VERSION
    body = DATA

    def __init__(self) -> None:
        self.objects = [{"Key": PATH, "VersionId": VERSION}]

    def get_object(self, **options: Any) -> dict[str, Any]:
        if self.failure:
            raise self.failure
        assert options["VersionId"] == VERSION
        return {
            "VersionId": self.read_version,
            "ContentLength": len(self.body),
            "Body": io.BytesIO(self.body),
            "SSEKMSKeyId": KEY,
        }

    def get_paginator(self, name: str) -> Any:
        assert name == "list_object_versions"
        return self

    def paginate(self, **kwargs: Any) -> list[dict[str, Any]]:
        return [{"Versions": self.objects}]


def reader(s3: S3Fixture) -> RecoveryReader:
    return RecoveryReader(s3, RecoveryKeys(None, KEY))


def test_reader_reconciles_exact_version_and_rejects_conflict() -> None:
    s3 = S3Fixture()
    digest = sha256(DATA).hexdigest()
    assert reader(s3).reconcile_lost_write(PATH, digest)["version"] == VERSION
    with pytest.raises(StorageUnavailable, match="RESTORE_ACK_CONFLICT"):
        reader(s3).reconcile_lost_write(PATH, "0" * 64)
    s3.objects.append({"Key": PATH, "VersionId": "another"})
    with pytest.raises(StorageUnavailable, match="RESTORE_ACK_AMBIGUOUS"):
        reader(s3).reconcile_lost_write(PATH, digest)


@pytest.mark.parametrize(
    "cause",
    [
        ClientError({"Error": {"Code": "NoSuchVersion"}}, "GetObject"),
        ReadTimeoutError(endpoint_url="https://synthetic.invalid"),
    ],
)
def test_missing_or_interrupted_download_fails_closed(cause: Exception) -> None:
    s3 = S3Fixture()
    s3.failure = cause
    with pytest.raises(StorageUnavailable, match="RESTORE_OBJECT_UNAVAILABLE"):
        reader(s3).download(PATH, VERSION)


def test_checksum_and_version_substitution_fail() -> None:
    s3 = S3Fixture()
    receipt = {
        "key": PATH,
        "version": VERSION,
        "sha256": sha256(DATA).hexdigest(),
        "bytes": len(DATA),
    }
    s3.body = b"different ciphertext"
    with pytest.raises(StorageUnavailable, match="RESTORE_OBJECT_INTEGRITY_INVALID"):
        reader(s3).checked(receipt)
    s3.read_version = "misdirected"
    with pytest.raises(StorageUnavailable, match="RESTORE_OBJECT_INTEGRITY_INVALID"):
        reader(s3).download(PATH, VERSION)


def test_inventory_cannot_escape_expected_snapshot_or_path() -> None:
    r = reader(S3Fixture())
    with pytest.raises(StorageUnavailable, match="RESTORE_INVENTORY_INVALID"):
        r.download("snapshots/../fixture", VERSION)
    with pytest.raises(StorageUnavailable, match="RESTORE_INVENTORY_INVALID"):
        r._validate(
            {"key": PATH},
            {
                "snapshot_id": "b" * 64,
                "format_version": 1,
                "state": "complete",
                "kms_key": KEY,
            },
        )


def test_missing_inventory_discovery_is_empty() -> None:
    source = S3Fixture()
    source.objects = []
    assert list(reader(source).discover()) == []


def test_unauthenticated_inventory_fails_closed() -> None:
    with pytest.raises(StorageUnavailable, match="RECOVERY_INVENTORY_INVALID"):
        list(reader(S3Fixture()).discover())


def test_kms_denial_blocks_key_bootstrap() -> None:
    class DeniedKms:
        def decrypt(self, **kwargs: Any) -> Any:
            raise ClientError({"Error": {"Code": "AccessDeniedException"}}, "Decrypt")

    with pytest.raises(StorageUnavailable, match="RECOVERY_KEY_UNAVAILABLE"):
        RecoveryKeys(DeniedKms(), KEY).recover(b"wrapped synthetic key")


def test_interrupted_concurrent_and_replayed_publication(tmp_path: Path) -> None:
    from dataops_ai.lake.independent_restore import recovery_workspace

    tmp_path = tmp_path.resolve()
    tmp_path.chmod(0o700)
    ready = tmp_path / "ready"
    with pytest.raises(InterruptedError):
        with recovery_workspace(tmp_path) as stage:
            (stage / "partial").write_text("unverified")
            assert not ready.exists()
            with pytest.raises(StorageUnavailable, match="RESTORE_CONCURRENT_RUN"):
                with recovery_workspace(tmp_path):
                    pytest.fail("Concurrent recovery obtained the lease")
            raise InterruptedError
    assert not ready.exists()
    assert not list(tmp_path.glob(".restore-*"))

    with recovery_workspace(tmp_path) as stage:
        (stage / "verified").write_text("verified")
        assert not ready.exists()
    assert (ready / "verified").read_text() == "verified"
    with pytest.raises(StorageUnavailable, match="RESTORE_ALREADY_PUBLISHED"):
        with recovery_workspace(tmp_path):
            pytest.fail("Replay modified a published recovery")
