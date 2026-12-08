"""Owner-controlled resilience state kept on the internal SSD."""

import fcntl
import os
import stat
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, ValidationError

Circuit = Literal["HEALTHY", "SUSPECT", "OPEN", "RECOVERING", "MAINTENANCE"]
Reason = Literal["storage_incident", "planned_maintenance", "recovery_validation"]
HISTORY_LIMIT = 100
TRANSIENT_LIMIT = 3
TRANSIENT_WINDOW = timedelta(seconds=60)
TRANSIENT_CODES = frozenset(
    {
        "storage_probe_timeout",
        "RUSTFS_UNAVAILABLE",
        "R2_UNAVAILABLE",
        "AWS_PRIMARY_UNAVAILABLE",
        "BACKUP_DESTINATION_UNAVAILABLE",
    }
)


class Transition(BaseModel, extra="forbid"):
    timestamp: datetime
    action: str
    reason: Reason


class State(BaseModel, extra="forbid"):
    maintenance: bool = False
    recovery_hold: bool = False
    model_store: Literal["primary", "fallback"] = "primary"
    model_switch_at: datetime | None = None
    circuit: Circuit = "HEALTHY"
    failure_code: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_]{1,64}$")
    transient_count: int = Field(default=0, ge=0, le=TRANSIENT_LIMIT)
    transient_since: datetime | None = None
    history: list[Transition] = Field(default_factory=list, max_length=HISTORY_LIMIT)


class StateUnavailable(RuntimeError):
    """The operator state could not be verified."""


def state_directory() -> Path:
    path = Path(
        os.environ.get("DATAOPS_RESILIENCE_STATE_DIR")
        or Path.home() / "Library/Application Support/DataOpsAI/Resilience"
    )
    existing = path
    while not existing.exists() and existing != existing.parent:
        existing = existing.parent
    if (
        not path.is_absolute()
        or path.resolve() != path
        or existing.stat().st_dev != Path.home().stat().st_dev
    ):
        raise StateUnavailable("resilience_state_requires_internal_directory")
    return path


def validate_owner(info: os.stat_result, directory: bool = False) -> None:
    valid_type = stat.S_ISDIR if directory else stat.S_ISREG
    mode = 0o700 if directory else 0o600
    if (
        not valid_type(info.st_mode)
        or info.st_uid != os.getuid()
        or stat.S_IMODE(info.st_mode) != mode
    ):
        raise StateUnavailable("resilience_state_permissions")


def read_state(directory: Path | None = None) -> State:
    try:
        directory = directory if directory is not None else state_directory()
        validate_owner(directory.lstat(), directory=True)
    except FileNotFoundError:
        return State()
    except OSError as exc:
        raise StateUnavailable("resilience_state_unreadable") from exc
    try:
        descriptor = os.open(directory / "state.json", os.O_RDONLY | os.O_NOFOLLOW)
        with os.fdopen(descriptor, "rb") as stream:
            validate_owner(os.fstat(stream.fileno()))
            return State.model_validate_json(stream.read(65536))
    except FileNotFoundError as exc:
        try:
            (directory / "state.initialized").lstat()
        except FileNotFoundError:
            return State()
        except OSError as lock_error:
            raise StateUnavailable("resilience_state_unreadable") from lock_error
        raise StateUnavailable("resilience_state_unreadable") from exc
    except (OSError, ValidationError) as exc:
        raise StateUnavailable("resilience_state_unreadable") from exc


def transition(
    action: Literal[
        "enable",
        "disable",
        "fault",
        "probe_ok",
        "recovering",
        "reopen",
        "primary",
        "fallback",
    ],
    reason: Reason,
    directory: Path | None = None,
    failure_code: str | None = None,
    observed_at: datetime | None = None,
) -> State:
    directory = directory if directory is not None else state_directory()
    directory.mkdir(parents=True, mode=0o700, exist_ok=True)
    validate_owner(directory.lstat(), directory=True)
    descriptor = os.open(
        directory / "state.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
    )
    with os.fdopen(descriptor, "rb") as lock:
        validate_owner(os.fstat(lock.fileno()))
        fcntl.flock(lock, fcntl.LOCK_EX)
        state = read_state(directory)
        initializes = not (directory / "state.json").exists()
        now = datetime.now(UTC)
        if action == "enable":
            if state.maintenance:
                return state
            state.maintenance = True
            state.recovery_hold = True
        elif action == "disable":
            if not state.maintenance:
                raise StateUnavailable("maintenance_not_active")
            state.maintenance = False
            state.circuit = "OPEN"
            state.failure_code = "recovery_authorization_required"
        elif action == "fault":
            if state.circuit == "OPEN":
                return state
            if (
                failure_code in TRANSIENT_CODES
                and state.circuit in ("HEALTHY", "SUSPECT")
                and not state.maintenance
            ):
                if (
                    state.transient_since is None
                    or now - state.transient_since >= TRANSIENT_WINDOW
                ):
                    state.transient_since = now
                    state.transient_count = 0
                state.transient_count += 1
                state.circuit = (
                    "OPEN" if state.transient_count >= TRANSIENT_LIMIT else "SUSPECT"
                )
            else:
                state.circuit = "OPEN"
            state.failure_code = failure_code
        elif action == "probe_ok":
            if (
                state.circuit != "SUSPECT"
                or state.maintenance
                or state.failure_code != failure_code
                or not state.history
                or state.history[-1].timestamp != observed_at
            ):
                return state
            state.circuit = "HEALTHY"
            state.failure_code = None
            state.transient_count = 0
            state.transient_since = None
        elif action in ("primary", "fallback"):
            now = datetime.now(UTC)
            if state.model_store == action and not initializes:
                return state
            if state.model_switch_at and now - state.model_switch_at < timedelta(
                minutes=5
            ):
                raise StateUnavailable("model_switch_cooldown")
            state.model_store = action
            state.model_switch_at = now
        elif action == "recovering":
            if state.maintenance or state.circuit != "OPEN":
                raise StateUnavailable("recovery_not_permitted")
            state.circuit = "RECOVERING"
        elif action == "reopen":
            if (
                state.maintenance
                or state.circuit != "RECOVERING"
                or not state.history
                or state.history[-1].timestamp != observed_at
            ):
                raise StateUnavailable("recovery_not_permitted")
            state.circuit = "HEALTHY"
            state.failure_code = None
            state.recovery_hold = False
            state.transient_count = 0
            state.transient_since = None
        else:
            raise StateUnavailable("invalid_transition")
        state.history = [
            *state.history[-(HISTORY_LIMIT - 1) :],
            Transition(timestamp=datetime.now(UTC), action=action, reason=reason),
        ]
        fd, pending = tempfile.mkstemp(dir=directory)
        try:
            with os.fdopen(fd, "w") as stream:
                stream.write(state.model_dump_json())
                stream.flush()
                os.fsync(stream.fileno())
            marker = os.open(
                directory / "state.initialized",
                os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW,
                0o600,
            )
            with os.fdopen(marker, "wb") as initialized:
                validate_owner(os.fstat(initialized.fileno()))
                os.fsync(initialized.fileno())
            os.replace(pending, directory / "state.json")
            root = os.open(directory, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(root)
            finally:
                os.close(root)
        finally:
            Path(pending).unlink(missing_ok=True)
        return state


def recovery_allowed() -> bool:
    try:
        state = read_state()
    except StateUnavailable:
        return False
    return not state.maintenance and not state.recovery_hold


def diagnostic(directory: Path | None = None) -> dict[str, str | bool]:
    try:
        state = read_state(directory)
    except StateUnavailable:
        return {"maintenance": True, "circuit": "MAINTENANCE"}
    return {
        "maintenance": state.maintenance,
        "recovery_hold": state.recovery_hold,
        "model_store": state.model_store,
        "failure_code": state.failure_code or "",
        "transient_count": str(state.transient_count),
        "circuit": "MAINTENANCE" if state.maintenance else state.circuit,
    }
