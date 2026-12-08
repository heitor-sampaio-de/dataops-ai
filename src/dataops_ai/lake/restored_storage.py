"""Filesystem adapter for explicitly isolated synthetic recovery drills."""

import os
from hashlib import sha256
from pathlib import Path
from tempfile import NamedTemporaryFile

from dataops_ai.config.settings import Settings
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.storage import ObjectIntegrityError
from dataops_ai.resilience import validate_owner

MAX_PAYLOAD = 64 * 1024 * 1024


class RestoredStore:
    def __init__(self, settings: Settings):
        if (
            settings.db_host != "127.0.0.1"
            or settings.db_port <= 1024
            or settings.db_port == 5432
            or settings.db_name != "dataops_recovery_qualification"
            or not settings.health_synthetic_only
        ):
            raise StorageUnavailable("RESTORE_CONFIGURATION_INVALID", "restore")
        path = Path(os.environ.get("DATAOPS_RESTORED_LAKE_DIR", ""))
        try:
            if not path.is_absolute() or path.resolve(strict=True) != path:
                raise StorageUnavailable("RESTORE_STORAGE_UNAVAILABLE", "restore")
            if path.stat().st_dev != Path.home().stat().st_dev:
                raise StorageUnavailable("RESTORE_STORAGE_UNAVAILABLE", "restore")
            validate_owner(path.lstat(), directory=True)
        except OSError:
            raise StorageUnavailable("RESTORE_STORAGE_UNAVAILABLE", "restore") from None
        self.root = path

    def _path(self, bucket: str, key: str) -> Path:
        path = self.root / bucket / key
        candidate = Path(key)
        if (
            bucket not in {"bronze", "silver", "gold", "quarantine"}
            or candidate.is_absolute()
            or ".." in candidate.parts
            or str(candidate) != key
            or not key.endswith(".parquet")
            or path.resolve() != path
        ):
            raise StorageUnavailable("RESTORE_CONFIGURATION_INVALID", "restore")
        return path

    def get(self, bucket: str, key: str) -> bytes:
        path = self._path(bucket, key)
        try:
            with path.open("rb") as stream:
                data = stream.read(MAX_PAYLOAD + 1)
        except OSError:
            raise StorageUnavailable("RESTORE_STORAGE_UNAVAILABLE", "restore") from None
        if len(data) > MAX_PAYLOAD or not key.endswith(
            f"/{sha256(data).hexdigest()}.parquet"
        ):
            raise ObjectIntegrityError("Restored object integrity check failed.")
        return data

    def put(self, bucket: str, key: str, data: bytes) -> None:
        if len(data) > MAX_PAYLOAD or not key.endswith(
            f"/{sha256(data).hexdigest()}.parquet"
        ):
            raise ObjectIntegrityError("Restored object integrity check failed.")
        path = self._path(bucket, key)
        path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        with NamedTemporaryFile(dir=path.parent, delete=False) as file:
            temporary = Path(file.name)
            try:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
