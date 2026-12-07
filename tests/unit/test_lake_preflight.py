from pathlib import Path
from uuid import UUID

import pytest
from typer.testing import CliRunner

from apps.cli.main import app
from dataops_ai.lake import preflight as lake

UUID_FIXTURE = UUID("5bf6853a-8500-4cf8-b396-c7c562c46873")
MOUNT_FIXTURE = Path("/Volumes/TestLake")


def metadata() -> dict[str, object]:
    return {
        "MountPoint": str(MOUNT_FIXTURE),
        "VolumeUUID": str(UUID_FIXTURE).upper(),
        "FilesystemType": "apfs",
        "Internal": False,
        "Encryption": True,
        "FileVault": True,
    }


def test_volume_identity_is_case_insensitive() -> None:
    lake.validate_volume(metadata(), UUID_FIXTURE, MOUNT_FIXTURE)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"MountPoint": None}, "mount_mismatch"),
        ({"MountPoint": "/System/Volumes/Data"}, "mount_mismatch"),
        ({"VolumeUUID": str(UUID(int=0))}, "volume_identity_mismatch"),
        ({"Internal": True}, "unsupported_volume"),
        ({"FilesystemType": "exfat"}, "unsupported_volume"),
        ({"Encryption": False}, "encryption_not_verified"),
        ({"FileVault": False}, "encryption_not_verified"),
    ],
)
def test_volume_rejection(change: dict[str, object], code: str) -> None:
    with pytest.raises(lake.StorageUnavailable) as failure:
        lake.validate_volume(metadata() | change, UUID_FIXTURE, MOUNT_FIXTURE)
    assert failure.value.diagnostic() == {
        "status": "blocked",
        "code": code,
        "resource": "external",
    }


def test_directory_guard_does_not_create_a_replacement(tmp_path: Path) -> None:
    missing = tmp_path / "objects"
    with pytest.raises(lake.StorageUnavailable, match="storage_path_unavailable"):
        lake.validate_directory(missing, tmp_path.stat().st_dev)
    assert not missing.exists()


def test_directory_guard_rejects_unsafe_paths(tmp_path: Path) -> None:
    path = tmp_path / "objects"
    path.mkdir()
    path.chmod(0o755)
    device = tmp_path.stat().st_dev
    with pytest.raises(lake.StorageUnavailable, match="storage_permissions_invalid"):
        lake.validate_directory(path, device)
    path.chmod(0o700)
    lake.validate_directory(path, device)
    with pytest.raises(lake.StorageUnavailable, match="storage_path_mismatch"):
        lake.validate_directory(path, device + 1)
    link = tmp_path / "query-tmp"
    link.symlink_to(path, target_is_directory=True)
    with pytest.raises(lake.StorageUnavailable, match="storage_path_mismatch"):
        lake.validate_directory(link, device)


@pytest.mark.parametrize("name", list(lake.THRESHOLDS))
def test_capacity_boundaries(name: str) -> None:
    critical, warning = lake.THRESHOLDS[name]
    with pytest.raises(lake.StorageUnavailable, match="capacity_critical"):
        lake.check_capacity(name, critical * lake.GIB - 1)
    assert lake.check_capacity(name, critical * lake.GIB).warning
    assert not lake.check_capacity(name, warning * lake.GIB).warning


def test_cli_blocks_before_docker_when_volume_missing(tmp_path: Path) -> None:
    missing = tmp_path / "unmounted"
    result = CliRunner().invoke(
        app,
        [
            "lake",
            "preflight",
            "--volume-uuid",
            str(UUID_FIXTURE),
            "--mount",
            str(missing),
        ],
    )
    assert result.exit_code == 1
    assert '"status": "blocked"' in result.stderr
    assert not missing.exists()
