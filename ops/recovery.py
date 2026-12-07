"""One-shot recovery for the existing macOS infrastructure."""

import argparse
import fcntl
import json
import os
import pwd
import random
import shutil
import stat
import subprocess
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx

from dataops_ai.config.settings import Settings
from dataops_ai.lake.preflight import (
    DEFAULT_MOUNT,
    StorageUnavailable,
    preflight,
    validate_directory,
)
from dataops_ai.resilience import recovery_allowed

ROOT = Path(__file__).resolve().parents[1]
EXPECTED = {
    "dataops-ai-postgres-1": ("5432/tcp", "5432"),
    "dataops-ai-airflow-1": ("8080/tcp", "8081"),
}
API_LABEL = "local.dataops.api-recovery"


class Blocked(Exception):
    pass


def command(*args: str, timeout: float = 5) -> subprocess.CompletedProcess[str]:
    if args[0] == "docker":
        args = ("docker", "--context", "desktop-linux", *args[1:])
    return subprocess.run(
        args, cwd=ROOT, capture_output=True, text=True, timeout=timeout, check=False
    )


@dataclass(frozen=True)
class Stage:
    name: str
    check: Callable[[], bool]
    attempts: int = 6


def coordinate(stages: list[Stage], audit: Callable[..., None]) -> bool:
    for stage in stages:
        began = time.monotonic()
        for attempt in range(1, stage.attempts + 1):
            try:
                ready = stage.check()
                code = "unavailable"
            except StorageUnavailable as exc:
                audit("blocked", stage=stage.name, code=exc.code, attempt=attempt)
                return False
            except Blocked:
                audit(
                    "blocked",
                    stage=stage.name,
                    code="unexpected_state",
                    attempt=attempt,
                )
                return False
            except subprocess.TimeoutExpired:
                ready, code = False, "timeout"
            except (OSError, ValueError, KeyError, TypeError, httpx.HTTPError):
                ready, code = False, "probe_failed"
            if ready:
                audit(
                    "ready",
                    stage=stage.name,
                    retries=attempt - 1,
                    duration_ms=round((time.monotonic() - began) * 1000),
                )
                break
            audit(
                "retry" if attempt < stage.attempts else "exhausted",
                stage=stage.name,
                attempt=attempt,
                code=code,
            )
            if attempt == stage.attempts:
                return False
            time.sleep(min(8, 2 ** (attempt - 1)) + random.uniform(0, 0.5))
    return True


def session(expected_user: str) -> bool:
    uid = pwd.getpwnam(expected_user).pw_uid
    if uid == 0 or os.getuid() != uid or Path("/dev/console").stat().st_uid != uid:
        raise Blocked
    return command("launchctl", "print", f"gui/{uid}").returncode == 0


def storage(volume: UUID) -> bool:
    preflight(volume)
    for name in (
        "ollama",
        "ollama/models",
        "ollama/models/blobs",
        "ollama/models/manifests",
    ):
        validate_directory(
            DEFAULT_MOUNT / "dataops-ai" / name, DEFAULT_MOUNT.stat().st_dev
        )
    return True


def listener(port: str) -> bool:
    result = command("lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fn")
    addresses = {
        line[1:] for line in result.stdout.splitlines() if line.startswith("n")
    }
    if addresses - {f"127.0.0.1:{port}"}:
        raise Blocked
    if result.returncode not in (0, 1) or result.stderr:
        raise Blocked
    return bool(addresses)


def bindings() -> bool:
    result = command("docker", "inspect", *EXPECTED)
    if result.returncode:
        return False
    for item in json.loads(result.stdout):
        ports, host = EXPECTED[item["Name"].lstrip("/")]
        config = item["HostConfig"]
        if (
            config["PortBindings"]
            != {ports: [{"HostIp": "127.0.0.1", "HostPort": host}]}
            or config["RestartPolicy"]["Name"] != "unless-stopped"
            or config["NetworkMode"] == "host"
        ):
            raise Blocked
        listener(host)
    return True


def endpoint(url: str, headers: dict[str, str] | None = None) -> httpx.Response:
    return httpx.get(url, headers=headers, timeout=httpx.Timeout(3), trust_env=False)


def stages(args: argparse.Namespace, config: Settings) -> list[Stage]:
    requested: set[str] = set()
    auth = {"Authorization": "Bearer " + config.api_token.get_secret_value()}

    def start_once(key: str, *argv: str) -> bool:
        if args.check_only or key in requested or not recovery_allowed():
            return False
        requested.add(key)
        if command(*argv, timeout=10).returncode:
            raise Blocked
        return True

    def docker() -> bool:
        if command("docker", "info", "--format", "{{.ServerVersion}}").returncode == 0:
            return True
        start_once("docker", "/usr/bin/open", "-a", "Docker")
        return False

    def container(name: str) -> bool:
        if not bindings():
            return False
        state = command("docker", "inspect", "--format", "{{.State.Status}}", name)
        if state.returncode:
            return False
        if state.stdout.strip() == "running":
            return True
        if state.stdout.strip() in ("exited", "created"):
            start_once(name, "docker", "start", name)
        return False

    def postgres() -> bool:
        name = "dataops-ai-postgres-1"
        return (
            container(name)
            and listener("5432")
            and command(
                "docker", "exec", name, "pg_isready", "-U", config.db_user
            ).returncode
            == 0
        )

    def airflow() -> bool:
        if not container("dataops-ai-airflow-1") or not listener("8081"):
            return False
        response = endpoint("http://127.0.0.1:8081/api/v2/monitor/health")
        if response.status_code != 200:
            return False
        return all(
            response.json()[part]["status"] == "healthy"
            for part in ("metadatabase", "scheduler", "triggerer", "dag_processor")
        )

    def ollama() -> bool:
        storage(args.volume_uuid)
        return (
            listener("11434") and endpoint("http://127.0.0.1:11434/api/tags").is_success
        )

    def api() -> bool:
        if listener("8000"):
            return True
        if args.check_only or "api" in requested or not recovery_allowed():
            return False
        definition = Path.home() / "Library/LaunchAgents" / f"{API_LABEL}.plist"
        info = definition.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
            raise Blocked
        if stat.S_IMODE(info.st_mode) != 0o600:
            raise Blocked
        requested.add("api")
        domain = f"gui/{os.getuid()}"
        target = f"{domain}/{API_LABEL}"
        if command("launchctl", "print", target).returncode:
            result = command("launchctl", "bootstrap", domain, str(definition))
            if result.returncode and command("launchctl", "print", target).returncode:
                raise Blocked
        # Without -k, kickstart never replaces a running instance.
        if command("launchctl", "kickstart", target, timeout=10).returncode:
            raise Blocked
        return False

    def ready(url: str) -> bool:
        result = endpoint(url + "/ready", auth)
        return result.status_code == 200 and result.json().get("status") == "ok"

    def security() -> bool:
        result = command(str(ROOT / ".venv/bin/dataops"), "security-check", timeout=30)
        if result.returncode or result.stdout.count("PASS:") != 12:
            return False
        response = endpoint("http://127.0.0.1:8000/v1/tools", auth)
        return response.is_success and all(
            item["risk_level"] == "READ_ONLY" for item in response.json()
        )

    return [
        Stage("session", lambda: session(args.user), 1),
        Stage("docker", docker, 10),
        Stage("bindings", bindings, 1),
        Stage("postgres", postgres),
        Stage("api", api),
        Stage("airflow", airflow, 10),
        Stage("ollama", ollama),
        Stage("readiness", lambda: ready("http://127.0.0.1:8000")),
        Stage("security", security, 2),
        Stage("tailnet", lambda: ready(args.tailnet.rstrip("/"))),
    ]


def notify_failure(stage: str) -> bool:
    """Submit one local banner. Never interpolate failure payloads into script."""
    if not shutil.which("osascript"):
        return False
    try:
        return (
            command(
                "osascript",
                "-e",
                "on run argv",
                "-e",
                'display notification (item 1 of argv) with title "DataOps degraded"',
                "-e",
                "end run",
                f"Blocked dependency: {stage}. See recovery audit.",
            ).returncode
            == 0
        )
    except (OSError, subprocess.TimeoutExpired):
        return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--user", required=True)
    parser.add_argument("--volume-uuid", type=UUID, required=True)
    parser.add_argument("--tailnet", required=True)
    parser.add_argument("--check-only", action="store_true")
    args = parser.parse_args()
    url = httpx.URL(args.tailnet)
    if (
        url.scheme != "https"
        or not url.host.endswith(".ts.net")
        or url.username
        or url.password
        or url.path != "/"
        or url.query
        or url.fragment
        or url.port is not None
    ):
        parser.error("Expected a bare HTTPS tailnet hostname.")
    # Verify this exact destination in the local Serve configuration before use.
    os.umask(0o077)
    directory = Path.home() / "Library/Logs/DataOpsRecovery"
    directory.mkdir(mode=0o700, exist_ok=True)
    validate_directory(directory, directory.parent.stat().st_dev)
    with (directory / "run.lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            print('{"state":"duplicate_suppressed"}')
            return 2
        path = directory / "events.jsonl"
        if path.exists() and path.stat().st_size >= 256 * 1024:
            path.replace(directory / "events.previous.jsonl")
        event = str(uuid4())
        started = time.monotonic()
        failed_stage = "configuration"

        def audit(state: str, **fields: str | int) -> None:
            nonlocal failed_stage
            if state in {"blocked", "exhausted"}:
                failed_stage = str(fields["stage"])
            line = json.dumps(
                {
                    "version": 1,
                    "event_id": event,
                    "state": state,
                    "timestamp": datetime.now(UTC).isoformat(),
                    **fields,
                }
            )
            with path.open("a") as output:
                output.write(line + "\n")
            print(line, flush=True)

        audit("started")
        if not recovery_allowed():
            audit("blocked", stage="maintenance", code="operator_hold")
            return 1
        config = Settings()
        if config.api_host != "127.0.0.1" or config.api_port != 8000:
            audit("degraded", code="unexpected_api_binding")
            return 1

        def verify_candidate() -> bool:
            suffix = url.host + ":443"
            result = command("tailscale", "serve", "status", "--json")
            if result.returncode:
                return False
            serve = json.loads(result.stdout)
            return (
                serve.get("Web", {})
                .get(suffix, {})
                .get("Handlers", {})
                .get("/", {})
                .get("Proxy")
                == "http://127.0.0.1:8000"
            ) and not any(serve.get("AllowFunnel", {}).values())

        checks = stages(args, config)
        checks.insert(-1, Stage("tailnet_configuration", verify_candidate, 1))
        okay = coordinate(checks, audit)
        audit(
            "recovered" if okay else "degraded",
            duration_ms=round((time.monotonic() - started) * 1000),
        )
        if not okay and not args.check_only:
            audit(
                "notification_submitted"
                if notify_failure(failed_stage)
                else "notification_unavailable"
            )
        return 0 if okay else 1


if __name__ == "__main__":
    raise SystemExit(main())
