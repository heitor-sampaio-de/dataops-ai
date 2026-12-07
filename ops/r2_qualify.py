"""S3 compatibility checks against an isolated synthetic R2 prefix."""

import io
import json
import os
from hashlib import sha256
from pathlib import Path
from time import perf_counter
from uuid import uuid4

from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.lake.r2 import R2Config, R2ObjectStore


def qualify() -> dict[str, object]:
    import duckdb
    from boto3.s3.transfer import TransferConfig
    from botocore.exceptions import ClientError

    from dataops_ai.lake.pipeline import SCHEMA, parquet
    from dataops_ai.lake.synthetic import samples

    config = R2Config.load()
    client = config.client()
    namespace = "qualification/" + uuid4().hex
    scratch = Path(os.environ["DATAOPS_R2_STATE_DIR"])
    store = R2ObjectStore(config, client, namespace, scratch)
    start = perf_counter()
    store.guard()
    t = perf_counter()
    print("Authenticated TLS HeadBucket passed.", flush=True)
    payload = parquet([dict(row) for row in samples(0, 1000)], SCHEMA)
    key = "smoke/" + sha256(payload).hexdigest() + ".parquet"
    location = store.location("bronze", key)
    store.put("bronze", key, payload)
    assert store.get("bronze", key) == payload
    object_head = client.head_object(**location)
    assert object_head["ContentLength"] == len(payload)
    found = client.list_objects_v2(
        Bucket=config.bucket, Prefix=namespace + "/bronze/", MaxKeys=2
    )
    assert [item["Key"] for item in found["Contents"]] == [location["Key"]]
    print("Put, Get, Head, List and SHA-256 passed.", flush=True)
    try:
        config.client(anonymous=True).get_object(**location)
    except ClientError as exc:
        status = exc.response["ResponseMetadata"]["HTTPStatusCode"]
        message = exc.response.get("Error", {}).get("Message", "").lower()
        assert status in (401, 403) or (status == 400 and "authorization" in message)
        print("Anonymous GetObject rejected, HTTP", status, flush=True)
    else:
        raise ValueError("Anonymous reads were accepted.")
    with client.get_object(**location, Range="bytes=0-3")["Body"] as response:
        assert response.read() == b"PAR1"
    print("Range read passed.", flush=True)

    # A generated 11 MiB object ensures two full 5 MiB multipart parts.
    multipart = b"0123456789abcdef" * (11 * 1024 * 1024 // 16)
    multi_key = namespace + "/multipart/check.bin"
    client.upload_fileobj(
        io.BytesIO(multipart),
        config.bucket,
        multi_key,
        ExtraArgs={
            "StorageClass": "STANDARD",
            "Metadata": {"sha256": sha256(multipart).hexdigest()},
        },
        Config=TransferConfig(
            multipart_threshold=5 * 1024**2,
            multipart_chunksize=5 * 1024**2,
            max_concurrency=1,
            use_threads=False,
        ),
    )
    with client.get_object(Bucket=config.bucket, Key=multi_key)["Body"] as body:
        assert (
            sha256(body.read(len(multipart) + 1)).digest() == sha256(multipart).digest()
        )

    aborted_key = namespace + "/multipart/aborted.bin"
    upload = client.create_multipart_upload(Bucket=config.bucket, Key=aborted_key)
    client.abort_multipart_upload(
        Bucket=config.bucket, Key=aborted_key, UploadId=upload["UploadId"]
    )
    try:
        client.head_object(Bucket=config.bucket, Key=aborted_key)
    except ClientError as exc:
        assert exc.response["ResponseMetadata"]["HTTPStatusCode"] == 404
    else:
        raise ValueError("An aborted upload became visible.")

    print("Multipart integrity and abort visibility passed.", flush=True)
    direct = "PASS"
    try:
        with duckdb.connect(
            config={
                "memory_limit": "256MB",
                "threads": "2",
                "allow_unsigned_extensions": "false",
            }
        ) as connection:
            import certifi

            extension = Path(os.environ["DATAOPS_R2_HTTPFS_EXTENSION"])
            if (
                not extension.is_absolute()
                or extension.resolve(strict=True) != extension
                or extension.stat().st_dev != Path.home().stat().st_dev
            ):
                raise ValueError("Expected the signed internal DuckDB extension.")
            connection.execute("LOAD '" + str(extension).replace("'", "''") + "'")
            connection.execute("SET enable_server_cert_verification = true")
            connection.execute("SET ca_cert_file = ?", [certifi.where()])
            connection.execute("SET s3_use_ssl = true")
            connection.execute("SET s3_url_style = 'path'")
            connection.execute(
                "SET s3_endpoint = ?", [config.endpoint.removeprefix("https://")]
            )
            connection.execute("SET s3_region = ?", [config.region])
            connection.execute(
                "SET s3_access_key_id = ?", [config.access.get_secret_value()]
            )
            connection.execute(
                "SET s3_secret_access_key = ?", [config.secret.get_secret_value()]
            )
            result = connection.execute(
                "SELECT count(*) FROM read_parquet(?)",
                [f"s3://{config.bucket}/{location['Key']}"],
            ).fetchone()
            assert result == (1000,)
    except (duckdb.Error, KeyError):
        # Keep remote diagnostics and connection values out of output.
        direct = "BLOCKED: remote query failed or httpfs unavailable"
    return {
        "namespace": namespace,
        "head_seconds": round(t - start, 3),
        "qualification_seconds": round(perf_counter() - start, 3),
        "bytes_written": len(payload) + len(multipart),
        "duckdb": direct,
        "anonymous_read_rejected": True,
        "multipart_verified": True,
    }


def main() -> int:
    from botocore.exceptions import BotoCoreError, ClientError

    try:
        print(json.dumps(qualify(), sort_keys=True))
    except (
        AssertionError,
        BotoCoreError,
        ClientError,
        OSError,
        ValueError,
        StorageUnavailable,
    ) as exc:
        print("R2 qualification did not pass:", type(exc).__name__)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
