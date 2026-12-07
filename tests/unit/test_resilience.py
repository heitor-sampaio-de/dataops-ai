import errno
from pathlib import Path
from typing import Literal
from uuid import UUID

import pytest

from dataops_ai.config.settings import Settings
from dataops_ai.lake import operations
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.resilience import StateUnavailable, read_state, transition


def test_maintenance_persists_and_disable_keeps_circuit_open(tmp_path: Path) -> None:
    directory = tmp_path / "state"
    transition("enable", "planned_maintenance", directory)
    assert read_state(directory).maintenance
    transition("disable", "planned_maintenance", directory)
    assert not read_state(directory).maintenance
    assert read_state(directory).circuit == "OPEN"
    assert (directory / "state.json").stat().st_mode & 0o777 == 0o600
    with pytest.raises(StateUnavailable):
        transition("reopen", "recovery_validation", directory)
    attempt = transition("recovering", "recovery_validation", directory)
    transition(
        "reopen",
        "recovery_validation",
        directory,
        observed_at=attempt.history[-1].timestamp,
    )
    assert read_state(directory).circuit == "HEALTHY"


def test_corrupt_state_fails_closed(tmp_path: Path) -> None:
    directory = tmp_path / "state"
    transition("enable", "planned_maintenance", directory)
    (directory / "state.json").write_text("invalid")
    with pytest.raises(StateUnavailable):
        read_state(directory)
    with pytest.raises(StateUnavailable):
        transition("disable", "planned_maintenance", directory)


@pytest.mark.parametrize("error", [errno.EIO, errno.ENODEV])
def test_io_errors_are_sanitized(error: int) -> None:
    assert operations.failure_code(OSError(error, "/sensitive/path")) == (
        "STORAGE_IO_FAILURE"
    )


@pytest.mark.parametrize(
    "code",
    ["volume_unavailable", "volume_identity_mismatch", "STORAGE_IO_FAILURE"],
)
def test_failure_opens_and_skips_subsequent_probe(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    directory = tmp_path / "state"
    monkeypatch.setattr(operations, "read_state", lambda: read_state(directory))

    def record(action: str, reason: str, *, failure_code: str) -> None:
        assert action == "fault" and reason == "storage_incident"
        transition("fault", "storage_incident", directory, failure_code)

    monkeypatch.setattr(operations, "transition", record)

    def fail(_identity: UUID, _mount: Path) -> None:
        raise StorageUnavailable(code, "external")

    monkeypatch.setattr(operations, "bounded_probe", fail)
    settings = Settings(lake_volume_uuid=UUID(int=1))
    with pytest.raises(StorageUnavailable, match=code):
        operations.require_storage(settings)
    with pytest.raises(StorageUnavailable, match="STORAGE_CIRCUIT_OPEN"):
        operations.require_storage(settings)
    assert not settings.lake_mount.is_relative_to(directory)


def test_model_selection_is_persistent_and_rate_limited(tmp_path: Path) -> None:
    directory = tmp_path / "state"
    transition("fallback", "recovery_validation", directory)
    assert read_state(directory).model_store == "fallback"
    same = transition("fallback", "recovery_validation", directory)
    assert len(same.history) == 1
    with pytest.raises(StateUnavailable, match="model_switch_cooldown"):
        transition("primary", "recovery_validation", directory)
    assert read_state(directory).model_store == "fallback"


def test_concurrent_failures_preserve_audit_and_open_circuit(tmp_path: Path) -> None:
    from concurrent.futures import ThreadPoolExecutor

    directory = tmp_path / "state"
    transition("enable", "storage_incident", directory)

    def fail(index: int) -> None:
        transition("fault", "storage_incident", directory, f"failure_{index}")

    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(fail, range(16)))
    state = read_state(directory)
    assert state.maintenance
    assert state.circuit == "OPEN"
    assert len(state.history) == 2


def test_worker_lease_blocks_concurrency_without_creating_circuit_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path / "state"
    monkeypatch.setattr(operations, "state_directory", lambda: directory)
    with operations.worker_slot():
        assert read_state(directory).circuit == "HEALTHY"
        with pytest.raises(StorageUnavailable, match="storage_worker_busy"):
            with operations.worker_slot():
                pytest.fail("A second worker must not enter")
    with operations.worker_slot():
        assert read_state(directory).circuit == "HEALTHY"


def test_deleted_initialized_state_is_not_silently_recreated(tmp_path: Path) -> None:
    directory = tmp_path / "state"
    transition("enable", "planned_maintenance", directory)
    (directory / "state.json").unlink()
    with pytest.raises(StateUnavailable):
        read_state(directory)
    with pytest.raises(StateUnavailable):
        transition("disable", "planned_maintenance", directory)


@pytest.mark.parametrize("code", ["storage_probe_timeout", "RUSTFS_UNAVAILABLE"])
def test_transient_escalation_and_recovery(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, code: str
) -> None:
    monkeypatch.setenv(
        "DATAOPS_RESILIENCE_STATE_DIR", str(tmp_path.resolve() / "state")
    )

    def fail() -> None:
        raise StorageUnavailable(code, "external")

    for level, count in (("SUSPECT", 1), ("SUSPECT", 2), ("OPEN", 3)):
        with pytest.raises(StorageUnavailable, match=code):
            operations.guarded_probe(fail, code, record_failure=True)
        assert read_state().circuit == level
        assert read_state().transient_count == count
    with pytest.raises(StorageUnavailable, match="STORAGE_CIRCUIT_OPEN"):
        operations.guarded_probe(fail, code, record_failure=True)
    transition("recovering", "recovery_validation")
    transition("fault", "storage_incident", failure_code=code)
    assert read_state().circuit == "OPEN"
    with pytest.raises(StateUnavailable, match="recovery_not_permitted"):
        transition("reopen", "recovery_validation")
    attempt = transition("recovering", "recovery_validation")
    assert (
        transition(
            "reopen", "recovery_validation", observed_at=attempt.history[-1].timestamp
        ).circuit
        == "HEALTHY"
    )


def test_probe_success_requires_same_fault_and_revision(tmp_path: Path) -> None:
    directory = tmp_path / "state"
    reason: Literal["storage_incident"] = "storage_incident"
    code = "RUSTFS_UNAVAILABLE"
    before = transition("fault", reason, directory, code)
    after = transition("fault", reason, directory, code)
    assert (
        transition(
            "probe_ok", reason, directory, code, before.history[-1].timestamp
        ).circuit
        == "SUSPECT"
    )
    assert (
        transition(
            "probe_ok",
            reason,
            directory,
            "storage_probe_timeout",
            after.history[-1].timestamp,
        ).circuit
        == "SUSPECT"
    )
    assert (
        transition(
            "probe_ok", reason, directory, code, after.history[-1].timestamp
        ).circuit
        == "HEALTHY"
    )


@pytest.mark.parametrize(
    "mode", ["HEALTHY", "SUSPECT", "OPEN", "RECOVERING", "MAINTENANCE"]
)
@pytest.mark.parametrize("action", ["enable", "disable", "recovering", "reopen"])
def test_operator_transition_matrix(
    tmp_path: Path,
    mode: str,
    action: Literal["enable", "disable", "recovering", "reopen"],
) -> None:
    directory = tmp_path / "state"
    if mode == "SUSPECT":
        transition("fault", "storage_incident", directory, "RUSTFS_UNAVAILABLE")
    elif mode in ("OPEN", "RECOVERING"):
        transition("fault", "storage_incident", directory, "STORAGE_IO_FAILURE")
        if mode == "RECOVERING":
            transition("recovering", "recovery_validation", directory)
    elif mode == "MAINTENANCE":
        transition("enable", "planned_maintenance", directory)
    outcomes = {
        ("MAINTENANCE", "disable"): "OPEN",
        ("OPEN", "recovering"): "RECOVERING",
        ("RECOVERING", "reopen"): "HEALTHY",
    }
    expected = "MAINTENANCE" if action == "enable" else outcomes.get((mode, action))
    if expected is None:
        with pytest.raises(StateUnavailable):
            transition(action, "recovery_validation", directory)
    else:
        history = read_state(directory).history
        result = transition(
            action,
            "recovery_validation",
            directory,
            observed_at=history[-1].timestamp if history else None,
        )
        assert ("MAINTENANCE" if result.maintenance else result.circuit) == expected


def test_obsolete_recovery_cannot_reopen_a_new_attempt(tmp_path: Path) -> None:
    directory = tmp_path / "state"
    transition("fault", "storage_incident", directory, "STORAGE_IO_FAILURE")
    first = transition("recovering", "recovery_validation", directory)
    transition("fault", "storage_incident", directory, "STORAGE_IO_FAILURE")
    second = transition("recovering", "recovery_validation", directory)
    with pytest.raises(StateUnavailable):
        transition(
            "reopen",
            "recovery_validation",
            directory,
            observed_at=first.history[-1].timestamp,
        )
    assert (
        transition(
            "reopen",
            "recovery_validation",
            directory,
            observed_at=second.history[-1].timestamp,
        ).circuit
        == "HEALTHY"
    )


def test_concurrent_transient_reports_saturate_the_failure_budget(
    tmp_path: Path,
) -> None:
    from concurrent.futures import ThreadPoolExecutor

    directory = tmp_path / "state"

    def fail(index: int) -> str:
        return transition(
            "fault", "storage_incident", directory, "RUSTFS_UNAVAILABLE"
        ).circuit

    with ThreadPoolExecutor(max_workers=4) as pool:
        assert "OPEN" in list(pool.map(fail, range(12)))
    state = read_state(directory)
    assert state.circuit == "OPEN"
    assert state.transient_count == 3
    assert len(state.history) == 3


def test_rustfs_relaunch_requires_current_recovery_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from dataops_ai.lake.startup import recovery_launch_permitted

    monkeypatch.setenv(
        "DATAOPS_RESILIENCE_STATE_DIR", str(tmp_path.resolve() / "state")
    )
    open_state = transition(
        "fault", "storage_incident", failure_code="STORAGE_IO_FAILURE"
    )
    with pytest.raises(StorageUnavailable):
        recovery_launch_permitted(open_state.history[-1].timestamp)
    attempt = transition("recovering", "recovery_validation")
    recovery_launch_permitted(attempt.history[-1].timestamp)
    transition("enable", "planned_maintenance")
    with pytest.raises(StorageUnavailable):
        recovery_launch_permitted(attempt.history[-1].timestamp)


def test_transient_window_expires_without_automatic_reopening(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from datetime import UTC, datetime, timedelta

    directory = tmp_path / "state"
    initial = transition("fault", "storage_incident", directory, "RUSTFS_UNAVAILABLE")

    class Later:
        @staticmethod
        def now(tz: object = None) -> datetime:
            assert initial.transient_since is not None
            return initial.transient_since.astimezone(UTC) + timedelta(seconds=61)

    monkeypatch.setattr("dataops_ai.resilience.datetime", Later)
    state = transition("fault", "storage_incident", directory, "RUSTFS_UNAVAILABLE")
    assert state.circuit == "SUSPECT"
    assert state.transient_count == 1


@pytest.mark.parametrize(
    "mode", ["HEALTHY", "SUSPECT", "OPEN", "RECOVERING", "MAINTENANCE"]
)
@pytest.mark.parametrize("event", ["confirmed_fault", "transient_fault", "probe_ok"])
def test_storage_event_transition_matrix(tmp_path: Path, mode: str, event: str) -> None:
    directory = tmp_path / "state"
    if mode == "SUSPECT":
        transition("fault", "storage_incident", directory, "RUSTFS_UNAVAILABLE")
    if mode in ("OPEN", "RECOVERING"):
        transition("fault", "storage_incident", directory, "STORAGE_IO_FAILURE")
    if mode == "RECOVERING":
        transition("recovering", "recovery_validation", directory)
    if mode == "MAINTENANCE":
        transition("enable", "planned_maintenance", directory)
    history = read_state(directory).history
    result = transition(
        "probe_ok" if event == "probe_ok" else "fault",
        "storage_incident",
        directory,
        "STORAGE_IO_FAILURE" if event == "confirmed_fault" else "RUSTFS_UNAVAILABLE",
        history[-1].timestamp if history else None,
    )
    expected = {
        "HEALTHY": ("OPEN", "SUSPECT", "HEALTHY"),
        "SUSPECT": ("OPEN", "SUSPECT", "HEALTHY"),
        "OPEN": ("OPEN", "OPEN", "OPEN"),
        "RECOVERING": ("OPEN", "OPEN", "RECOVERING"),
        "MAINTENANCE": ("MAINTENANCE", "MAINTENANCE", "MAINTENANCE"),
    }[mode][("confirmed_fault", "transient_fault", "probe_ok").index(event)]
    assert ("MAINTENANCE" if result.maintenance else result.circuit) == expected


def test_read_only_probe_does_not_persist_storage_failure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    directory = tmp_path.resolve() / "state"
    monkeypatch.setenv("DATAOPS_RESILIENCE_STATE_DIR", str(directory))

    def outage() -> None:
        raise StorageUnavailable("RUSTFS_UNAVAILABLE", "rustfs")

    with pytest.raises(StorageUnavailable, match="RUSTFS_UNAVAILABLE"):
        operations.guarded_probe(outage, "RUSTFS_UNAVAILABLE", record_failure=False)
    assert read_state().circuit == "HEALTHY"
    assert not directory.exists()
