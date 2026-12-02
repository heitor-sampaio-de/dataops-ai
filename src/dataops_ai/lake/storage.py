"""A small storage interface with immutable, content-addressed writes."""

from base64 import b64encode
from hashlib import sha256
from typing import Any, Protocol


class ObjectStore(Protocol):
    def put(self, bucket: str, key: str, data: bytes) -> None: ...
    def get(self, bucket: str, key: str) -> bytes: ...


class S3ObjectStore:
    """Wrap a configured boto3-compatible client without owning credentials."""

    def __init__(self, client: Any) -> None:
        self.client = client

    def put(self, bucket: str, key: str, data: bytes) -> None:
        digest = sha256(data)
        if not key.endswith(f"/{digest.hexdigest()}.parquet"):
            raise ValueError("Object key does not match the payload digest.")
        self.client.put_object(
            Bucket=bucket,
            Key=key,
            Body=data,
            ServerSideEncryption="AES256",
            ContentType="application/vnd.apache.parquet",
            ChecksumSHA256=b64encode(digest.digest()).decode("ascii"),
        )

    def get(self, bucket: str, key: str) -> bytes:
        response = self.client.get_object(Bucket=bucket, Key=key)
        stream = response["Body"]
        try:
            data: bytes = stream.read(64 * 1024 * 1024 + 1)
        finally:
            stream.close()
        if len(data) > 64 * 1024 * 1024:
            raise ValueError("Parquet object exceeds the read budget.")
        if not key.endswith(f"/{sha256(data).hexdigest()}.parquet"):
            raise ValueError("Published object integrity check failed.")
        return data
