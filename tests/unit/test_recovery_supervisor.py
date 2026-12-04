import subprocess
from argparse import Namespace
from pathlib import Path
from uuid import UUID

import pytest

from dataops_ai.config.settings import Settings
from dataops_ai.lake.preflight import StorageUnavailable
from ops import recovery


@pytest.mark.parametrize("code", ["volume_unavailable", "volume_identity_mismatch"])
def test_storage_failure_stops_dependency_chain(code: str) -> None:
    states: list[str] = []

    def unavailable() -> bool:
        raise StorageUnavailable(code, "external")

    def record(state: str, **fields: object) -> None:
        assert fields["code"] == code
        states.append(state)

    assert not recovery.coordinate(
        [
            recovery.Stage("storage", unavailable),
            recovery.Stage("docker", lambda: pytest.fail("Docker was called")),
        ],
        record,
    )
    assert states == ["blocked"]


@pytest.mark.parametrize("stage", ["docker", "postgres", "readiness"])
def test_timeout_exhaustion_is_bounded_and_redacted(
    monkeypatch: pytest.MonkeyPatch, stage: str
) -> None:
    delays: list[float] = []
    events: list[tuple[str, dict[str, object]]] = []
    monkeypatch.setattr("ops.recovery.time.sleep", delays.append)
    monkeypatch.setattr("ops.recovery.random.uniform", lambda *_: 0.25)

    def probe() -> bool:
        raise subprocess.TimeoutExpired(["private-command", "private-argument"], 5)

    def record(state: str, **fields: object) -> None:
        events.append((state, fields))

    assert not recovery.coordinate([recovery.Stage(stage, probe, 3)], record)
    assert delays == [1.25, 2.25]
    assert [state for state, _ in events] == ["retry", "retry", "exhausted"]
    assert "private" not in repr(events)


def test_listener_rejects_wildcard(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        recovery,
        "command",
        lambda *args: subprocess.CompletedProcess(args, 0, "n*:8000\n", ""),
    )
    with pytest.raises(recovery.Blocked):
        recovery.listener("8000")


@pytest.mark.parametrize("exit_code", [0, 1])
def test_notification_submits_once_without_command_output(
    monkeypatch: pytest.MonkeyPatch, exit_code: int
) -> None:
    calls: list[tuple[str, ...]] = []

    def submit(*args: str) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, exit_code, "", "private error")

    monkeypatch.setattr("ops.recovery.shutil.which", lambda _: "/usr/bin/osascript")
    monkeypatch.setattr(recovery, "command", submit)
    assert recovery.notify_failure("storage") == (exit_code == 0)
    assert len(calls) == 1
    assert calls[0][-1] == "Blocked dependency: storage. See recovery audit."


def test_notification_without_osascript(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("ops.recovery.shutil.which", lambda _: None)
    assert not recovery.notify_failure("storage")


def test_persistent_api_recovery_uses_existing_job(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    definition = tmp_path / "Library/LaunchAgents" / f"{recovery.API_LABEL}.plist"
    definition.parent.mkdir(parents=True)
    definition.write_text("test fixture")
    definition.chmod(0o600)
    monkeypatch.setattr(Path, "home", lambda: tmp_path)
    monkeypatch.setattr(recovery, "listener", lambda _: False)
    calls: list[tuple[str, ...]] = []

    def launchctl(*args: str, timeout: float = 5) -> subprocess.CompletedProcess[str]:
        calls.append(args)
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(recovery, "command", launchctl)
    args = Namespace(check_only=False, volume_uuid=UUID(int=0), user="test", tailnet="")
    stage = next(s for s in recovery.stages(args, Settings()) if s.name == "api")
    assert stage.check() is False
    assert stage.check() is False
    assert [args[1] for args in calls] == ["print", "kickstart"]
