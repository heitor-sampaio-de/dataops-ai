"""Host-side storage guard shared by lake workers and readiness."""

import errno
import fcntl
import json
import os
import ssl
import subprocess
import sys
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryFile
from urllib.parse import urlsplit
from uuid import UUID

import httpx

from dataops_ai.config.settings import INTERNAL_SYNTHETIC_DB, Settings
from dataops_ai.lake.preflight import (
    StorageUnavailable,
    internal_synthetic_preflight,
    preflight,
)
from dataops_ai.resilience import (
    State,
    StateUnavailable,
    read_state,
    state_directory,
    transition,
    validate_owner,
)

PROBE_LIMIT = 8
IO_CODES = {errno.EIO, errno.ENODEV}
RUSTFS_OUTAGE = "RUSTFS_UNAVAILABLE"


def failure_code(error: OSError) -> str:
    if error.errno == errno.ETIMEDOUT:
        return "storage_probe_timeout"
    return "STORAGE_IO_FAILURE" if error.errno in IO_CODES else "filesystem_unavailable"


def bounded_probe(identity: UUID, mount: Path, *, internal: bool = False) -> None:
    directory = state_directory()
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    validate_owner(directory.lstat(), directory=True)
    fd = os.open(
        directory / "probe.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(fd, "rb") as lock:
        validate_owner(os.fstat(lock.fileno()))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise StorageUnavailable("storage_probe_busy", "external") from exc
        with TemporaryFile() as output:
            process = subprocess.Popen(
                [
                    sys.executable,
                    "-m",
                    "dataops_ai.lake.operations",
                    str(identity),
                    str(mount),
                    *(["internal-synthetic"] if internal else []),
                ],
                stdin=subprocess.DEVNULL,
                stdout=output,
                stderr=subprocess.DEVNULL,
                pass_fds=(lock.fileno(),),
            )
            try:
                process.wait(timeout=PROBE_LIMIT)
            except subprocess.TimeoutExpired as exc:
                process.terminate()
                # A kernel-blocked child retains the lock until it exits.
                raise StorageUnavailable("storage_probe_timeout", "external") from exc
            output.seek(0)
            if process.returncode:
                try:
                    code = json.load(output)
                except ValueError:
                    code = "filesystem_unavailable"
                raise StorageUnavailable(code, "external")


@contextmanager
def worker_slot() -> Iterator[None]:
    """A blocked worker retains the single internal lease until it exits."""
    directory = state_directory()
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    validate_owner(directory.lstat(), directory=True)
    fd = os.open(
        directory / "worker.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(fd, "rb") as lock:
        validate_owner(os.fstat(lock.fileno()))
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise StorageUnavailable("storage_worker_busy", "external") from exc
        yield


def require_storage(settings: Settings, *, record_failure: bool = True) -> None:
    backend = os.environ.get("DATAOPS_LAKE_BACKEND", "rustfs")
    if settings.lake_storage_profile == "internal-synthetic":
        if (
            backend != "rustfs"
            or settings.lake_volume_uuid is None
            or state_directory() != settings.lake_mount / "state"
        ):
            raise StorageUnavailable(
                "internal_synthetic_configuration_invalid", "internal"
            )
        identity = settings.lake_volume_uuid
        internal_endpoint = os.getenv("DATAOPS_LAKE_S3_ENDPOINT", "")
        if not internal_endpoint or urlsplit(internal_endpoint).port in (None, 19090):
            raise StorageUnavailable(
                "internal_synthetic_configuration_invalid", "internal"
            )
        guarded_probe(
            lambda: bounded_probe(identity, settings.lake_mount, internal=True),
            "storage_probe_timeout",
            record_failure=record_failure,
        )
        guarded_probe(
            lambda: probe_rustfs(
                internal_endpoint, os.environ.get("DATAOPS_LAKE_S3_CA")
            ),
            RUSTFS_OUTAGE,
            record_failure=record_failure,
        )
        return
    if settings.db_name == INTERNAL_SYNTHETIC_DB:
        raise StorageUnavailable("internal_synthetic_configuration_invalid", "internal")
    if backend == "restore":
        from dataops_ai.lake.restored_storage import RestoredStore

        RestoredStore(settings)
        return
    if backend == "aws":
        from dataops_ai.lake.aws_primary import configured_store as aws_store
        from dataops_ai.lake.aws_primary import qualification_state as aws_state

        if record_failure:
            aws_store(settings).guard()
        else:
            try:
                state = read_state(aws_state(settings))
            except StateUnavailable:
                raise StorageUnavailable("AWS_PRIMARY_CIRCUIT_OPEN", "aws") from None
            if state.maintenance or state.circuit != "HEALTHY":
                raise StorageUnavailable("AWS_PRIMARY_CIRCUIT_OPEN", "aws")
        return
    if backend == "r2":
        from dataops_ai.lake.r2 import configured_store, qualification_state

        if record_failure:
            configured_store(settings).guard()
        else:
            try:
                state = read_state(qualification_state(settings))
            except StateUnavailable:
                raise StorageUnavailable("R2_CIRCUIT_OPEN", "r2") from None
            if state.maintenance or state.circuit not in ("HEALTHY", "SUSPECT"):
                raise StorageUnavailable("R2_CIRCUIT_OPEN", "r2")
            if state.circuit == "SUSPECT":
                raise StorageUnavailable("R2_UNAVAILABLE", "r2")
        return
    if backend != "rustfs" or settings.db_name in {
        "dataops_r2_qualification",
        "dataops_aws_primary_qualification",
    }:
        raise StorageUnavailable("storage_configuration_invalid", "external")
    if settings.lake_volume_uuid is None:
        raise StorageUnavailable("volume_identity_unconfigured", "external")
    require_volume(
        settings.lake_volume_uuid, settings.lake_mount, record_failure=record_failure
    )
    endpoint = os.environ.get("DATAOPS_LAKE_S3_ENDPOINT")
    if endpoint:
        guarded_probe(
            lambda: probe_rustfs(endpoint, os.environ.get("DATAOPS_LAKE_S3_CA")),
            RUSTFS_OUTAGE,
            record_failure=record_failure,
        )


def probe_rustfs(endpoint: str, certificate: str | None) -> None:
    parsed = urlsplit(endpoint)
    if (
        parsed.scheme != "https"
        or parsed.hostname not in ("127.0.0.1", "localhost")
        or parsed.username is not None
        or parsed.password is not None
        or parsed.path not in ("", "/")
        or parsed.query
        or parsed.fragment
        or not certificate
    ):
        raise StorageUnavailable("storage_configuration_invalid", "rustfs")
    try:
        with httpx.Client(
            verify=ssl.create_default_context(cafile=certificate),
            timeout=2,
            trust_env=False,
        ) as client:
            with client.stream("GET", endpoint.rstrip("/") + "/health") as response:
                if response.status_code >= 500:
                    raise StorageUnavailable(RUSTFS_OUTAGE, "rustfs")
                if response.status_code not in (200, 403, 404):
                    raise StorageUnavailable("storage_configuration_invalid", "rustfs")
    except (OSError, httpx.TransportError) as exc:
        raise StorageUnavailable(RUSTFS_OUTAGE, "rustfs") from exc


def require_volume(identity: UUID, mount: Path, *, record_failure: bool = True) -> None:
    guarded_probe(
        lambda: bounded_probe(identity, mount),
        "storage_probe_timeout",
        record_failure=record_failure,
    )


def ensure_permitted() -> State:
    state = read_state()
    if state.maintenance:
        raise StorageUnavailable("MAINTENANCE_ACTIVE", "external")
    if state.circuit not in ("HEALTHY", "SUSPECT"):
        raise StorageUnavailable("STORAGE_CIRCUIT_OPEN", "external")
    return state


def guarded_probe(
    probe: Callable[[], None], transient_code: str, *, record_failure: bool
) -> None:
    try:
        initial = ensure_permitted()
        try:
            probe()
        except StorageUnavailable as exc:
            if record_failure and exc.code != "storage_probe_busy":
                transition("fault", "storage_incident", failure_code=exc.code)
            raise
        if record_failure and initial.circuit == "SUSPECT" and initial.history:
            transition(
                "probe_ok",
                "storage_incident",
                failure_code=transient_code,
                observed_at=initial.history[-1].timestamp,
            )
        ensure_permitted()
    except (StateUnavailable, OSError) as exc:
        raise StorageUnavailable("STORAGE_CIRCUIT_OPEN", "external") from exc


def probe_main() -> int:
    try:
        if sys.argv[3:] == ["internal-synthetic"]:
            internal_synthetic_preflight(UUID(sys.argv[1]), Path(sys.argv[2]))
        else:
            preflight(UUID(sys.argv[1]), Path(sys.argv[2]))
    except StorageUnavailable as exc:
        print(json.dumps(exc.code))
        return 1
    except OSError as exc:
        print(json.dumps(failure_code(exc)))
        return 1
    return 0


def guarded_query[T](check: Callable[[], None], query: Callable[[], T]) -> T:
    """Release a materialized query result only after rechecking storage."""
    check()
    result = query()
    check()
    return result


def guarded_publication[T, R](
    check: Callable[[], None],
    stage: Callable[[], T],
    publish: Callable[[T], R],
) -> R:
    """Publish verified staged objects through one catalog transaction.

    The staging callback must not advance a checkpoint or create reader-visible
    references. The catalog callback owns the atomic manifest and checkpoint
    commit. Staged objects from an interrupted batch remain unreferenced.
    """
    check()
    staged = stage()
    check()
    return publish(staged)


if __name__ == "__main__":
    raise SystemExit(probe_main())
