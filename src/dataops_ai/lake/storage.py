"""A small storage interface with immutable, content-addressed writes."""

from base64 import b64encode
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from typing import Any, Protocol

from dataops_ai.lake.operations import RUSTFS_OUTAGE
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.resilience import StateUnavailable, transition


@contextmanager
def classify_storage_operation() -> Iterator[None]:
    from botocore.exceptions import (
        ClientError,
        ConnectionError,
        HTTPClientError,
    )

    def unavailable() -> StorageUnavailable:
        try:
            transition("fault", "storage_incident", failure_code=RUSTFS_OUTAGE)
        except (OSError, StateUnavailable):
            return StorageUnavailable("STORAGE_CIRCUIT_OPEN", "rustfs")
        return StorageUnavailable(RUSTFS_OUTAGE, "rustfs")

    try:
        yield
    except (ConnectionError, HTTPClientError):
        raise unavailable() from None
    except ClientError as exc:
        status = exc.response.get("ResponseMetadata", {}).get("HTTPStatusCode")
        if isinstance(status, int) and status >= 500:
            raise unavailable() from None
        if status in (401, 403):
            raise StorageUnavailable("RUSTFS_ACCESS_DENIED", "rustfs") from None
        raise StorageUnavailable("RUSTFS_OBJECT_UNAVAILABLE", "rustfs") from None


class ObjectStore(Protocol):
    def put(self, bucket: str, key: str, data: bytes) -> None: ...
    def get(self, bucket: str, key: str) -> bytes: ...


class ObjectIntegrityError(ValueError):
    """Object bytes did not match their committed content address."""


class S3ObjectStore:
    """Wrap a configured boto3-compatible client without owning credentials."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def put(self, bucket: str, key: str, data: bytes) -> None:
        digest = sha256(data)
        if not key.endswith(f"/{digest.hexdigest()}.parquet"):
            raise ValueError("Object key does not match the payload digest.")
        with classify_storage_operation():
            self.client.put_object(
                Bucket=bucket,
                Key=key,
                Body=data,
                ServerSideEncryption="AES256",
                ContentType="application/vnd.apache.parquet",
                ChecksumSHA256=b64encode(digest.digest()).decode("ascii"),
            )

    def get(self, bucket: str, key: str) -> bytes:
        with classify_storage_operation():
            return self._download(bucket, key)

    def _download(self, bucket: str, key: str) -> bytes:
        response = self.client.get_object(Bucket=bucket, Key=key)
        stream = response["Body"]
        try:
            data: bytes = stream.read(64 * 1024 * 1024 + 1)
        finally:
            stream.close()
        if len(data) > 64 * 1024 * 1024:
            raise ValueError("Parquet object exceeds the read budget.")
        if not key.endswith(f"/{sha256(data).hexdigest()}.parquet"):
            raise ObjectIntegrityError("Published object integrity check failed.")
        return data
