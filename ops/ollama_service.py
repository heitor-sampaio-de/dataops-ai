"""Operator-selected model store for a future managed Ollama job."""

import argparse
import fcntl
import os
import socket
from pathlib import Path
from uuid import UUID

from dataops_ai.lake.operations import require_volume
from dataops_ai.lake.preflight import StorageUnavailable
from dataops_ai.resilience import (
    StateUnavailable,
    read_state,
    recovery_allowed,
    state_directory,
    transition,
    validate_owner,
)
from ops.model_store import build


def model_root(primary: Path, fallback: Path, choice: str) -> Path:
    if choice == "fallback":
        if (
            fallback.resolve(strict=True) != fallback
            or fallback.stat().st_dev != Path.home().stat().st_dev
        ):
            raise ValueError("Fallback store must be internal")
        build(fallback)
        return fallback
    return primary


def listener_present() -> bool:
    with socket.socket() as probe:
        probe.settimeout(1)
        return probe.connect_ex(("127.0.0.1", 11434)) == 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=("primary", "fallback", "serve"))
    parser.add_argument("--primary", required=True, type=Path)
    parser.add_argument("--fallback", required=True, type=Path)
    parser.add_argument("--mount", required=True, type=Path)
    parser.add_argument("--identity", required=True, type=UUID)
    parser.add_argument("--executable", required=True, type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.action == "serve" and not recovery_allowed():
            raise StateUnavailable("operator_hold")
        state = read_state()
        directory = state_directory()
        directory.mkdir(parents=True, mode=0o700, exist_ok=True)
        validate_owner(directory.lstat(), directory=True)
        descriptor = os.open(
            directory / "ollama.lock", os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600
        )
        with os.fdopen(descriptor, "rb") as lock:
            validate_owner(os.fstat(lock.fileno()))
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if listener_present():
                raise StateUnavailable("ollama_already_running")
            choice = args.action if args.action != "serve" else state.model_store
            if choice == "primary":
                require_volume(args.identity, args.mount)
                build(args.primary)
            selected = model_root(args.primary, args.fallback, choice)
            if args.action == "primary":
                transition("primary", "recovery_validation")
            elif args.action == "fallback":
                transition("fallback", "recovery_validation")
            else:
                if not recovery_allowed():
                    raise StateUnavailable("operator_hold")
                binary = args.executable.resolve(strict=True)
                if binary.stat().st_dev != Path.home().stat().st_dev:
                    raise ValueError("Ollama executable must be internal")
                os.set_inheritable(lock.fileno(), True)
                os.environ["OLLAMA_MODELS"] = str(selected)
                os.environ["OLLAMA_HOST"] = "127.0.0.1:11434"
                os.execv(binary, [str(binary), "serve"])
    except (OSError, StateUnavailable, StorageUnavailable, ValueError, KeyError):
        print("MODEL_STORE_UNAVAILABLE")
        return 1
    print("Model selection saved. Start requires a separate operator action.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
