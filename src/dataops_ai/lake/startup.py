"""Start only the preserved synthetic RustFS image after host validation."""

import os
import stat
import subprocess
from datetime import datetime
from pathlib import Path
from uuid import UUID

from dataops_ai.lake.operations import bounded_probe, require_volume
from dataops_ai.lake.preflight import (
    StorageUnavailable,
    validate_directory,
)
from dataops_ai.resilience import read_state

IMAGE = "sha256:2cd4a76afc25aa48d94ee9c9950a05ac1c3357d0a5cf94acb9bb60ab1a098b3f"
CONTAINER = "dataops-rustfs-synthetic"


def recovery_launch_permitted(recovery_attempt: datetime) -> None:
    state = read_state()
    if (
        state.maintenance
        or state.circuit != "RECOVERING"
        or not state.history
        or state.history[-1].timestamp != recovery_attempt
    ):
        raise StorageUnavailable("STORAGE_CIRCUIT_OPEN", "rustfs")


def start_storage(
    volume_uuid: UUID,
    mount: Path,
    runtime_dir: Path,
    *,
    recovery_attempt: datetime | None = None,
) -> None:
    if recovery_attempt is None:
        require_volume(volume_uuid, mount)
    else:
        recovery_launch_permitted(recovery_attempt)
        bounded_probe(volume_uuid, mount)
    base = mount / "dataops-ai"
    device = base.stat().st_dev
    if not runtime_dir.is_relative_to(base) or "," in str(runtime_dir):
        raise StorageUnavailable("storage_path_mismatch", "rustfs")
    validate_directory(runtime_dir, device)
    data = runtime_dir / "data"
    tls = runtime_dir / "tls"
    config = runtime_dir / "credentials.env"
    try:
        for directory in (data, tls):
            if directory.resolve(strict=True) != directory:
                raise StorageUnavailable("storage_path_mismatch", "rustfs")
            if not directory.is_dir() or directory.stat().st_dev != device:
                raise StorageUnavailable("storage_path_mismatch", "rustfs")
        for file in (config, tls / "rustfs_cert.pem", tls / "rustfs_key.pem"):
            info = file.stat(follow_symlinks=False)
            if not stat.S_ISREG(info.st_mode) or info.st_dev != device:
                raise StorageUnavailable("storage_path_mismatch", "rustfs")
        info = config.stat()
        if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600:
            raise StorageUnavailable("storage_permissions_invalid", "rustfs")
        settings = dict(
            item.split("=", 1)
            for item in config.read_text().splitlines()
            if item and not item.startswith("#")
        )
        permitted = {
            "RUSTFS_ACCESS_KEY",
            "RUSTFS_SECRET_KEY",
            "RUSTFS_CONSOLE_ENABLE",
            "RUSTFS_TLS_PATH",
            "RUSTFS_ADDRESS",
            "RUSTFS_KMS_ENABLE",
            "RUSTFS_KMS_BACKEND",
            "RUSTFS_KMS_LOCAL_KEY_DIR",
            "RUSTFS_KMS_KEY_DIR",
            "RUSTFS_KMS_LOCAL_MASTER_KEY",
            "RUSTFS_KMS_DEFAULT_KEY_ID",
        }
        if settings.keys() - permitted:
            raise StorageUnavailable("storage_configuration_invalid", "rustfs")
        if (
            settings.get("RUSTFS_KMS_ENABLE") != "true"
            or settings.get("RUSTFS_KMS_BACKEND") != "local"
            or settings.get("RUSTFS_KMS_KEY_DIR") != "/data/kms"
            or not settings.get("RUSTFS_KMS_LOCAL_MASTER_KEY")
            or not settings.get("RUSTFS_KMS_DEFAULT_KEY_ID")
        ):
            raise StorageUnavailable("storage_configuration_invalid", "rustfs")
        key = settings.get("RUSTFS_ACCESS_KEY", "")
        secret = settings.get("RUSTFS_SECRET_KEY", "")
        if len(key) < 16 or len(secret) < 32:
            raise StorageUnavailable("storage_credentials_invalid", "rustfs")
    except (OSError, ValueError):
        raise StorageUnavailable("storage_configuration_invalid", "rustfs") from None
    if recovery_attempt is not None:
        recovery_launch_permitted(recovery_attempt)
    try:
        subprocess.run(
            [
                "docker",
                "run",
                "--detach",
                "--pull",
                "never",
                "--name",
                CONTAINER,
                "--platform",
                "linux/arm64",
                "--read-only",
                "--cap-drop",
                "ALL",
                "--security-opt",
                "no-new-privileges",
                "--memory",
                "768m",
                "--cpus",
                "2",
                "--tmpfs",
                "/tmp:rw,nosuid,nodev,noexec,size=64m",
                "--publish",
                "127.0.0.1:19090:9000",
                "--mount",
                f"type=bind,src={data},dst=/data",
                "--mount",
                f"type=bind,src={tls},dst=/tls,readonly",
                "--env-file",
                str(config),
                "--env",
                "RUSTFS_CONSOLE_ENABLE=false",
                "--env",
                "RUSTFS_ADDRESS=0.0.0.0:9000",
                "--env",
                "RUSTFS_TLS_PATH=/tls",
                IMAGE,
            ],
            capture_output=True,
            check=True,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        raise StorageUnavailable("storage_start_failed", "rustfs") from None
