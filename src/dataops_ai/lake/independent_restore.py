"""Restore authenticated objects using only the approved AWS reader."""

import fcntl
import os
import re
from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path, PurePosixPath
from tempfile import TemporaryDirectory
from typing import Any

from dataops_ai.lake.encryption import Envelope
from dataops_ai.lake.independent_backup import ARTIFACT_KEY, BUCKET, KEY
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.recovery_keys import RecoveryKeys
from dataops_ai.resilience import validate_owner

_PREFIX = "snapshots/backup/"
_MAX_READ = 64 * 1024 * 1024
_INVENTORY_PATH = re.compile(r"snapshots/backup/([a-f0-9]{64})/inventory\.json")


def _invalid(code: str = "RESTORE_INVENTORY_INVALID") -> StorageUnavailable:
    return StorageUnavailable(code, "restore")


@contextmanager
def recovery_workspace(root: Path) -> Iterator[Path]:
    """Publish disposable recovery artifacts only after caller verification.

    The caller must validate its disposable database before leaving the context
    and must launch services only from the published directory.
    """
    if (
        not root.is_absolute()
        or root.resolve(strict=True) != root
        or root.stat().st_dev != Path.home().stat().st_dev
    ):
        raise _invalid("RESTORE_CONFIGURATION_INVALID")
    validate_owner(root.lstat(), directory=True)
    descriptor = os.open(
        root / "restore.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(descriptor, "rb") as lock:
        validate_owner(os.fstat(lock.fileno()))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise _invalid("RESTORE_CONCURRENT_RUN") from None
        ready = root / "ready"
        if ready.exists() or ready.is_symlink():
            raise _invalid("RESTORE_ALREADY_PUBLISHED")
        with TemporaryDirectory(prefix=".restore-", dir=root) as temporary:
            staging = Path(temporary) / "artifacts"
            staging.mkdir(mode=0o700)
            yield staging
            staging.rename(ready)


class RecoveryReader:
    def __init__(self, s3: Any, keys: RecoveryKeys):
        self.s3 = s3
        self.keys = keys

    def download(self, key: str, version: str) -> bytes:
        from botocore.exceptions import BotoCoreError, ClientError

        path = PurePosixPath(key)
        if not key.startswith("snapshots/") or ".." in path.parts or not version:
            raise _invalid()
        try:
            response = self.s3.get_object(Bucket=BUCKET, Key=key, VersionId=version)
            with response["Body"] as stream:
                data = stream.read(_MAX_READ + 1)
        except (BotoCoreError, ClientError):
            raise _invalid("RESTORE_OBJECT_UNAVAILABLE") from None
        if (
            response.get("VersionId") != version
            or response.get("SSEKMSKeyId") != KEY
            or len(data) > _MAX_READ
            or len(data) != response.get("ContentLength")
        ):
            raise _invalid("RESTORE_OBJECT_INTEGRITY_INVALID")
        return bytes(data)

    def discover(self) -> Iterator[tuple[dict[str, Any], dict[str, Any]]]:
        pages = self.s3.get_paginator("list_object_versions")
        for page in pages.paginate(Bucket=BUCKET, Prefix=_PREFIX):
            for entry in page.get("Versions", []):
                if not _INVENTORY_PATH.fullmatch(entry["Key"]):
                    continue
                body = self.download(entry["Key"], entry["VersionId"])
                receipt = {
                    "key": entry["Key"],
                    "version": entry["VersionId"],
                    "bytes": len(body),
                    "sha256": sha256(body).hexdigest(),
                }
                inventory, _ = self.keys.open_inventory(entry["Key"], body)
                self._validate(receipt, inventory)
                yield receipt, inventory

    def checked(self, receipt: Mapping[str, Any]) -> bytes:
        data = self.download(receipt["key"], receipt["version"])
        if (
            sha256(data).hexdigest() != receipt["sha256"]
            or len(data) != receipt["bytes"]
        ):
            raise _invalid("RESTORE_OBJECT_INTEGRITY_INVALID")
        return data

    def _validate(
        self, receipt: Mapping[str, Any], inventory: Mapping[str, Any]
    ) -> None:
        path = _INVENTORY_PATH.fullmatch(receipt["key"])
        if (
            not path
            or inventory.get("snapshot_id") != path.group(1)
            or inventory.get("format_version") != 1
            or inventory.get("state") != "complete"
            or inventory.get("kms_key") != KEY
        ):
            raise _invalid()

    def load_chain(
        self, receipt: Mapping[str, Any]
    ) -> tuple[dict[str, Any], dict[str, dict[int, bytes]]]:
        owners: dict[str, dict[int, bytes]] = {}
        root = None
        pending = [receipt]
        while pending:
            if len(owners) >= 1024:
                raise _invalid()
            current = pending.pop()
            inventory, versions = self.keys.open_inventory(
                current["key"], self.checked(current)
            )
            self._validate(current, inventory)
            identifier = inventory["snapshot_id"]
            if identifier in owners:
                raise _invalid()
            owners[identifier] = versions
            if root is None:
                root = inventory
            dependencies = inventory["dependencies"]
            if not isinstance(dependencies, list) or len(dependencies) > 1:
                raise _invalid()
            pending.extend(dependencies)
        assert root is not None
        return root, owners

    def artifact(
        self,
        receipt: Mapping[str, Any],
        owner: str,
        owners: Mapping[str, dict[int, bytes]],
    ) -> bytes:
        key = receipt["key"]
        if not key.startswith(f"{_PREFIX}{owner}/") or owner not in owners:
            raise _invalid()
        ciphertext = self.checked(receipt)
        return Envelope(1, lambda _: owners[owner][ARTIFACT_KEY]).open(
            ciphertext, key.encode()
        )

    def lake_objects(
        self, inventory: Mapping[str, Any], owners: Mapping[str, dict[int, bytes]]
    ) -> Iterator[tuple[str, str, bytes]]:
        seen = set()
        for ref in inventory["objects"].values():
            layer, key = ref["layer"], ref["original_key"]
            path = PurePosixPath(key)
            logical = layer, key
            if (
                layer not in {"bronze", "silver", "gold", "quarantine"}
                or path.is_absolute()
                or ".." in path.parts
                or str(path) != key
                or not key.endswith(".parquet")
                or logical in seen
            ):
                raise _invalid()
            seen.add(logical)
            data = self.artifact(ref["receipt"], ref["artifact_key_owner"], owners)
            if sha256(data).hexdigest() != ref["source_sha256"]:
                raise _invalid("RESTORE_OBJECT_INTEGRITY_INVALID")
            yield layer, key, data

    def reconcile_lost_write(self, key: str, expected_sha256: str) -> dict[str, Any]:
        pages = self.s3.get_paginator("list_object_versions")
        candidates = [
            obj["VersionId"]
            for page in pages.paginate(Bucket=BUCKET, Prefix=key)
            for obj in page.get("Versions", [])
            if obj["Key"] == key
        ]
        if len(candidates) != 1:
            raise _invalid("RESTORE_ACK_AMBIGUOUS")
        data = self.download(key, candidates[0])
        if sha256(data).hexdigest() != expected_sha256:
            raise _invalid("RESTORE_ACK_CONFLICT")
        return {
            "key": key,
            "version": candidates[0],
            "bytes": len(data),
            "sha256": expected_sha256,
        }
