"""Fail-closed launcher for disposable Docker services on the Mac host."""

import json
import os
import re
import subprocess
from time import monotonic, sleep


class DisposableServiceError(RuntimeError):
    pass


def validate_bindings(
    bindings: object, expected: dict[str, int], *, effective: bool
) -> None:
    if not isinstance(bindings, dict):
        raise DisposableServiceError("Docker did not report port bindings.")
    provided = {key: value for key, value in bindings.items() if value is not None}
    if set(provided) != set(expected) or (not effective and provided != bindings):
        raise DisposableServiceError("Unexpected published ports.")
    for key, port in expected.items():
        if provided[key] != [{"HostIp": "127.0.0.1", "HostPort": str(port)}]:
            raise DisposableServiceError("Only explicit IPv4 loopback is permitted.")


def validate_listeners(output: str, port: int) -> None:
    names = [line[1:] for line in output.splitlines() if line.startswith("n")]
    if not names or any(name != f"127.0.0.1:{port}" for name in names):
        raise DisposableServiceError(
            "The effective listener is absent or not loopback."
        )


def _docker(*arguments: str) -> str:
    try:
        result = subprocess.run(
            ["docker", "--context", "desktop-linux", *arguments],
            text=True,
            capture_output=True,
            check=True,
            timeout=30,
        )
        return result.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        raise DisposableServiceError("Local Docker operation failed.") from None


def _inspect(container: str, field: str) -> object:
    return json.loads(_docker("container", "inspect", "--format", field, container))


def launch(options: list[str], image: str, expected: dict[str, int]) -> str:
    """Inspect the created container before any host listener can be opened."""
    identity = _docker("create", "--pull", "never", *options, image)
    if not re.fullmatch(r"[0-9a-f]{64}", identity):
        raise DisposableServiceError("Unexpected Docker container identity.")
    try:
        network = _inspect(identity, "{{json .HostConfig.NetworkMode}}")
        if network not in ("bridge", "default"):
            raise DisposableServiceError(
                "Disposable service requires bridge networking."
            )
        if _inspect(identity, "{{json .HostConfig.PublishAllPorts}}") is not False:
            raise DisposableServiceError("Automatic publication is forbidden.")
        validate_bindings(
            _inspect(identity, "{{json .HostConfig.PortBindings}}"),
            expected,
            effective=False,
        )
        _docker("start", identity)
        validate_bindings(
            _inspect(identity, "{{json .NetworkSettings.Ports}}"),
            expected,
            effective=True,
        )
        deadline = monotonic() + 3
        for port in expected.values():
            while True:
                result = subprocess.run(
                    ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fn"],
                    text=True,
                    capture_output=True,
                    check=False,
                    timeout=3,
                )
                if result.stdout or monotonic() >= deadline:
                    validate_listeners(result.stdout, port)
                    break
                sleep(0.1)
    except BaseException:
        # Only the exact ID returned by create can be cleaned up here.
        try:
            _docker("rm", "-f", "-v", identity)
        except DisposableServiceError:
            if _docker("ps", "-aq", "--filter", f"id={identity}"):
                raise DisposableServiceError(
                    "Listener check failed and container cleanup must be verified."
                ) from None
        raise
    return identity


POSTGRES_IMAGE = (
    "postgres@sha256:f9cf3e1f0066f0eb0c48707d864f0ac5941e9ff454a072077d97a4d278d07d73"
)


def launch_postgres(port: int) -> str:
    if not 1024 <= port <= 65535 or len(os.getenv("POSTGRES_PASSWORD", "")) < 24:
        raise DisposableServiceError("Supply a disposable password and high host port.")
    return launch(
        [
            "--rm",
            "--name",
            "dataops-phase66-postgres",
            "--network",
            "bridge",
            "--memory",
            "512m",
            "--cpus",
            "1",
            "--publish",
            f"127.0.0.1:{port}:5432",
            "--env",
            "POSTGRES_PASSWORD",
            "--env",
            "POSTGRES_USER=dataops",
            "--env",
            "POSTGRES_DB=dataops",
        ],
        POSTGRES_IMAGE,
        {"5432/tcp": port},
    )
