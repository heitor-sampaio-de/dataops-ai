from hashlib import sha256
from pathlib import Path
from unittest.mock import Mock

import pytest
from botocore.exceptions import EndpointConnectionError

from dataops_ai.config.settings import Settings
from dataops_ai.lake.aws_primary import AWSPrimaryStore, qualification_state
from dataops_ai.lake.encryption import Envelope
from dataops_ai.lake.preflight import StorageUnavailable


def test_primary_keys_omit_source_identifiers_and_only_accept_envelopes(
    tmp_path: Path,
) -> None:
    client = Mock()
    store = AWSPrimaryStore(client, "primary", "a" * 32, tmp_path / "state", "bronze")
    plain = b"synthetic-private-identifier"
    plain_key = f"identifier/2026-12-08/{sha256(plain).hexdigest()}.parquet"
    with pytest.raises(StorageUnavailable, match="AWS_PRIMARY_ENCRYPTION_REQUIRED"):
        store.put("bronze", plain_key, plain)
    client.put_object.assert_not_called()

    data = Envelope(1, lambda _: b"x" * 32).seal(plain, b"fixture")
    digest = sha256(data).hexdigest()
    store.put("bronze", f"identifier/2026-12-08/{digest}.parquet", data)
    request = client.put_object.call_args.kwargs
    assert request["Key"] == f"qualification/bronze/{'a' * 32}/{digest}.parquet"
    assert request["ServerSideEncryption"] == "AES256"
    assert request["ContentType"] == "application/octet-stream"
    assert "Metadata" not in request and plain not in request["Body"]


def test_primary_rejects_stable_database() -> None:
    with pytest.raises(StorageUnavailable, match="AWS_PRIMARY_QUALIFICATION_ONLY"):
        qualification_state(Settings(lake_enabled=True, db_port=5432))


def test_primary_circuit_bounds_remote_retries(tmp_path: Path) -> None:
    client = Mock()
    client.list_objects_v2.side_effect = EndpointConnectionError(
        endpoint_url="https://synthetic.invalid"
    )
    store = AWSPrimaryStore(
        client, "primary", "a" * 32, tmp_path / "state", "analytics"
    )
    for _ in range(3):
        with pytest.raises(StorageUnavailable, match="AWS_PRIMARY_UNAVAILABLE"):
            store.guard()
    with pytest.raises(StorageUnavailable, match="AWS_PRIMARY_CIRCUIT_OPEN"):
        store.guard()
    assert client.list_objects_v2.call_count == 3
