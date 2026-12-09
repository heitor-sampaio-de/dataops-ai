from uuid import uuid4

import pytest
from pydantic import ValidationError

from dataops_ai.config.settings import Settings
from dataops_ai.lake.preflight import (
    INTERNAL,
    StorageUnavailable,
    validate_internal_volume,
    validate_volume,
)


def test_internal_volume_is_never_accepted_by_external_preflight() -> None:
    identity = uuid4()
    metadata = {
        "MountPoint": str(INTERNAL),
        "VolumeUUID": str(identity),
        "FilesystemType": "apfs",
        "Internal": True,
        "Encryption": True,
        "FileVault": True,
    }
    validate_internal_volume(metadata, identity)
    with pytest.raises(StorageUnavailable, match="unsupported_volume"):
        validate_volume(metadata, identity, INTERNAL)
    with pytest.raises(StorageUnavailable, match="internal_volume_identity_mismatch"):
        validate_internal_volume(metadata, uuid4())
    with pytest.raises(StorageUnavailable, match="encryption_not_verified"):
        validate_internal_volume({**metadata, "FileVault": False}, identity)


@pytest.mark.parametrize("real_data", [True, False])
def test_internal_profile_rejects_unqualified_runtime(real_data: bool) -> None:
    with pytest.raises(ValidationError, match="isolated authenticated runtime"):
        Settings(
            lake_storage_profile="internal-synthetic",
            health_synthetic_only=not real_data,
        )


def test_explicit_profile_accepts_only_disposable_configuration() -> None:
    from secrets import token_hex

    from dataops_ai.config.settings import INTERNAL_SYNTHETIC_DB

    values = {
        "lake_storage_profile": "internal-synthetic",
        "db_name": INTERNAL_SYNTHETIC_DB,
        "db_host": "127.0.0.1",
        "db_port": 15432,
        "api_host": "127.0.0.1",
        "api_port": 18443,
        "lake_volume_uuid": uuid4(),
        "lake_enabled": True,
        "health_ingestion_enabled": True,
        "health_synthetic_only": True,
        "api_auth_enabled": True,
        "api_token": token_hex(32),
        "health_credential_pepper": token_hex(32),
    }
    assert Settings.model_validate(values).lake_storage_profile == "internal-synthetic"
    for override in (
        {"health_synthetic_only": False},
        {"db_port": 5432},
        {"api_port": 8000},
        {"db_name": "dataops"},
        {"api_host": "0.0.0.0"},
        {"api_public_health": True},
        {"playground_enabled": True},
    ):
        with pytest.raises(ValidationError):
            Settings.model_validate({**values, **override})


def test_internal_preflight_rejects_external_and_shared_paths() -> None:
    from pathlib import Path

    from dataops_ai.lake.preflight import internal_synthetic_preflight

    for path in (Path("/Volumes/DataOpsLake"), Path("/private/tmp/shared")):
        with pytest.raises(StorageUnavailable, match="storage_path_mismatch"):
            internal_synthetic_preflight(uuid4(), path)
