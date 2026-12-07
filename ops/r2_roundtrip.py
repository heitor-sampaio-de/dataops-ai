"""Checksum-verified round trip for a synthetic Parquet object."""

import os
from hashlib import sha256
from pathlib import Path
from uuid import uuid4

from dataops_ai.lake.pipeline import SCHEMA, parquet
from dataops_ai.lake.r2 import R2Config, R2ObjectStore
from dataops_ai.lake.storage import ObjectStore, S3ObjectStore
from dataops_ai.lake.synthetic import samples


def copy_verified(
    source: ObjectStore, target: ObjectStore, key: str, target_key: str
) -> str:
    payload = source.get("gold", key)
    digest = sha256(payload).hexdigest()
    if not target_key.endswith(f"/{digest}.parquet"):
        raise ValueError("Backup key does not preserve the content digest.")
    target.put("gold", target_key, payload)
    if sha256(target.get("gold", target_key)).hexdigest() != digest:
        raise ValueError("Restored object did not match the verified source.")
    return digest


def main() -> int:
    import boto3
    from botocore.config import Config
    from botocore.exceptions import BotoCoreError, ClientError

    from dataops_ai.lake.preflight import StorageUnavailable

    try:
        endpoint = os.environ["QUAL_RUSTFS_URL"]
        if not endpoint.startswith("https://127.0.0.1:"):
            raise ValueError("Expected disposable loopback TLS RustFS.")
        rust = S3ObjectStore(
            boto3.session.Session().client(
                "s3",
                endpoint_url=endpoint,
                verify=os.environ["QUAL_RUSTFS_CA"],
                region_name="us-east-1",
                aws_access_key_id=os.environ["QUAL_RUSTFS_KEY"],
                aws_secret_access_key=os.environ["QUAL_RUSTFS_SECRET"],
                config=Config(
                    s3={"addressing_style": "path"},
                    connect_timeout=4,
                    read_timeout=10,
                    retries={"total_max_attempts": 1},
                    proxies={},
                ),
            )
        )
        cfg = R2Config.load()
        r2 = R2ObjectStore(
            cfg,
            cfg.client(),
            "qualification/" + uuid4().hex,
            Path(os.environ["DATAOPS_R2_STATE_DIR"]),
        )
        r2.guard()
        payload = parquet([dict(row) for row in samples(0, 1000)], SCHEMA)
        digest = sha256(payload).hexdigest()
        original = f"backup-fixture/{digest}.parquet"
        restored = f"restored-fixture/{digest}.parquet"
        rust.put("gold", original, payload)
        assert copy_verified(rust, r2, original, original) == digest
        assert copy_verified(r2, rust, original, restored) == digest
        print("Verified RustFS → R2 → RustFS:", len(payload), "bytes; SHA-256", digest)
        print("R2 namespace:", r2.namespace)
    except (
        AssertionError,
        BotoCoreError,
        ClientError,
        KeyError,
        OSError,
        StorageUnavailable,
        ValueError,
    ) as exc:
        print("Round trip did not pass:", type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
