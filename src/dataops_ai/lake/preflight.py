"""Host-side guard for the Mac Data Lake. Never reads recovery credentials."""

import errno
import os
import plistlib
import re
import shutil
import stat
import subprocess
from collections.abc import Mapping
from pathlib import Path
from uuid import UUID

from pydantic import BaseModel

GIB = 1024**3
DEFAULT_MOUNT = Path("/Volumes/DataOpsLake")
INTERNAL = Path("/System/Volumes/Data")
THRESHOLDS = {
    "internal": (12, 20),
    "external": (16, 32),
    "objects": (12, 24),
    "query_temp": (4, 8),
    "docker_vm": (8, 16),
}


class Capacity(BaseModel):
    resource: str
    available_bytes: int
    critical_bytes: int
    warning_bytes: int

    @property
    def warning(self) -> bool:
        return self.available_bytes < self.warning_bytes


class StorageUnavailable(RuntimeError):
    """Safe operational diagnostic for callers, with a stable reason code."""

    def __init__(self, code: str, resource: str) -> None:
        super().__init__(f"Data Lake preflight failed for {resource} ({code}).")
        self.code = code
        self.resource = resource

    def diagnostic(self) -> dict[str, str]:
        return {"status": "blocked", "code": self.code, "resource": self.resource}


def disk_metadata(mount: Path) -> dict[str, object]:
    try:
        result = subprocess.run(
            ["/usr/sbin/diskutil", "info", "-plist", str(mount)],
            capture_output=True,
            check=True,
            timeout=3,
        )
        metadata = plistlib.loads(result.stdout)
    except (
        OSError,
        ValueError,
        plistlib.InvalidFileException,
        subprocess.SubprocessError,
    ):
        raise StorageUnavailable("volume_unavailable", "external") from None
    if not isinstance(metadata, dict):
        raise StorageUnavailable("volume_unavailable", "external")
    return metadata


def validate_volume(
    metadata: Mapping[str, object], expected_uuid: UUID, mount: Path
) -> None:
    # diskutil can report the internal boot volume for an ordinary /Volumes directory.
    if metadata.get("MountPoint") != str(mount):
        raise StorageUnavailable("mount_mismatch", "external")
    if str(metadata.get("VolumeUUID", "")).casefold() != str(expected_uuid):
        raise StorageUnavailable("volume_identity_mismatch", "external")
    if (
        metadata.get("Internal") is not False
        or metadata.get("FilesystemType") != "apfs"
    ):
        raise StorageUnavailable("unsupported_volume", "external")
    if metadata.get("Encryption") is not True or metadata.get("FileVault") is not True:
        raise StorageUnavailable("encryption_not_verified", "external")


def check_capacity(resource: str, available_bytes: int) -> Capacity:
    critical, warning = THRESHOLDS[resource]
    if available_bytes < critical * GIB:
        raise StorageUnavailable("capacity_critical", resource)
    return Capacity(
        resource=resource,
        available_bytes=available_bytes,
        critical_bytes=critical * GIB,
        warning_bytes=warning * GIB,
    )


def validate_directory(path: Path, device: int) -> None:
    try:
        actual = path.stat(follow_symlinks=False)
        if (
            path.resolve(strict=True) != path
            or not stat.S_ISDIR(actual.st_mode)
            or actual.st_dev != device
        ):
            raise StorageUnavailable("storage_path_mismatch", path.name)
        if (
            actual.st_uid != os.geteuid()
            or stat.S_IMODE(actual.st_mode) != 0o700
            or not os.access(path, os.R_OK | os.W_OK | os.X_OK)
        ):
            raise StorageUnavailable("storage_permissions_invalid", path.name)
    except (OSError, RuntimeError) as exc:
        if isinstance(exc, StorageUnavailable):
            raise
        if isinstance(exc, OSError) and exc.errno in (errno.EIO, errno.ENODEV):
            raise StorageUnavailable("STORAGE_IO_FAILURE", "external") from None
        raise StorageUnavailable("storage_path_unavailable", path.name) from None


def preflight(expected_uuid: UUID, mount: Path = DEFAULT_MOUNT) -> list[Capacity]:
    validate_volume(disk_metadata(mount), expected_uuid, mount)
    try:
        if (
            mount.resolve(strict=True) != mount
            or mount.stat().st_dev == INTERNAL.stat().st_dev
        ):
            raise StorageUnavailable("mount_mismatch", "external")
        device = mount.stat().st_dev
        lake = mount / "dataops-ai"
        targets = {"objects": lake / "objects", "query_temp": lake / "query-tmp"}
        for directory in (lake, *targets.values()):
            validate_directory(directory, device)
        return [
            check_capacity(resource, shutil.disk_usage(path).free)
            for resource, path in {
                "internal": INTERNAL,
                "external": mount,
                **targets,
            }.items()
        ]
    except OSError as exc:
        if exc.errno in (errno.EIO, errno.ENODEV):
            raise StorageUnavailable("STORAGE_IO_FAILURE", "external") from None
        raise StorageUnavailable("filesystem_unavailable", "external") from None


def docker_vm_capacity() -> Capacity:
    """Read the VM overlay capacity using a local, already-present image."""
    try:
        output = subprocess.run(
            [
                "docker",
                "run",
                "--rm",
                "--pull",
                "never",
                "--network",
                "none",
                "--read-only",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--entrypoint",
                "/bin/sh",
                "apache/airflow:3.2.2-python3.12",
                "-c",
                "df -Pk / | tail -n 1",
            ],
            capture_output=True,
            check=True,
            text=True,
            timeout=15,
        ).stdout.split()
        available = int(output[3]) * 1024
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        raise StorageUnavailable("capacity_unavailable", "docker_vm") from None
    return check_capacity("docker_vm", available)


INTERNAL_SYNTHETIC_LIMIT = 512 * 1024**2


def validate_internal_volume(metadata: Mapping[str, object], expected: UUID) -> None:
    if (
        metadata.get("MountPoint") != str(INTERNAL)
        or str(metadata.get("VolumeUUID", "")).casefold() != str(expected)
        or metadata.get("Internal") is not True
        or metadata.get("FilesystemType") != "apfs"
    ):
        raise StorageUnavailable("internal_volume_identity_mismatch", "internal")
    if metadata.get("Encryption") is not True or metadata.get("FileVault") is not True:
        raise StorageUnavailable("encryption_not_verified", "internal")


def internal_synthetic_preflight(expected: UUID, root: Path) -> None:
    if root.parent != Path("/private/tmp") or not re.fullmatch(
        r"dataops-internal-qualification-[a-f0-9]{16}", root.name
    ):
        raise StorageUnavailable("storage_path_mismatch", "internal")
    validate_internal_volume(disk_metadata(INTERNAL), expected)
    device = INTERNAL.stat().st_dev
    validate_directory(root, device)
    validate_directory(root / "objects", device)
    validate_directory(root / "query-tmp", device)
    check_capacity("internal", shutil.disk_usage(root).free)
    total = entries = 0
    for directory in (root / "objects", root / "query-tmp"):

        def failed(error: OSError) -> None:
            raise error

        for base, dirs, files in os.walk(directory, onerror=failed, followlinks=False):
            for name in (*dirs, *files):
                info = (Path(base) / name).lstat()
                if info.st_dev != device or not (
                    stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)
                ):
                    raise StorageUnavailable("storage_path_mismatch", "internal")
                entries += 1
                if stat.S_ISREG(info.st_mode):
                    total += max(info.st_size, info.st_blocks * 512)
                if entries > 20_000 or total > INTERNAL_SYNTHETIC_LIMIT:
                    raise StorageUnavailable(
                        "internal_storage_budget_exceeded", "internal"
                    )
