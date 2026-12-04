"""Network preflight for repository development service launch targets."""

import argparse
import json
import os
import subprocess
from contextlib import suppress
from time import monotonic, sleep

from dataops_ai.lake.disposable import (
    DisposableServiceError,
    validate_bindings,
    validate_listeners,
)

COMPOSE_TARGETS = {"postgres": (5432, None), "airflow": (8080, 8081)}


def validate_compose(config: object) -> None:
    if not isinstance(config, dict) or not isinstance(config.get("services"), dict):
        raise DisposableServiceError("Missing rendered Compose services.")
    for name, service in config["services"].items():
        if name not in COMPOSE_TARGETS or not isinstance(service, dict):
            raise DisposableServiceError("Unexpected Compose service.")
        if (
            service.get("network_mode") is not None
            or service.get("privileged")
            or service.get("use_api_socket")
        ):
            raise DisposableServiceError(
                "Compose service can escape network isolation."
            )
        target, fixed_port = COMPOSE_TARGETS[name]
        ports = service.get("ports", [])
        if not isinstance(ports, list) or len(ports) > 1:
            raise DisposableServiceError("Unexpected published Compose ports.")
        for binding in ports:
            if (
                not isinstance(binding, dict)
                or binding.get("host_ip") != "127.0.0.1"
                or binding.get("target") != target
                or binding.get("protocol", "tcp") != "tcp"
                or binding.get("mode", "ingress") not in {"ingress", "host"}
            ):
                raise DisposableServiceError("Unsafe Compose binding.")
            published = str(binding.get("published", ""))
            if (
                not published.isascii()
                or not published.isdecimal()
                or len(published) > 5
                or not 1024 <= int(published) <= 65535
                or (fixed_port is not None and int(published) != fixed_port)
            ):
                raise DisposableServiceError("Unexpected published Compose port.")
    networks = config.get("networks", {})
    if not isinstance(networks, dict) or any(
        not isinstance(network, dict)
        or network.get("external")
        or network.get("driver") not in (None, "bridge")
        or network.get("driver_opts")
        for network in networks.values()
    ):
        raise DisposableServiceError("Compose requires an isolated bridge network.")


def check_compose(arguments: list[str]) -> dict[str, object]:
    rendered = subprocess.run(
        ["docker", "compose", *arguments, "config", "--format", "json"],
        check=True,
        capture_output=True,
        text=True,
        timeout=20,
    )
    config: object = json.loads(rendered.stdout)
    validate_compose(config)
    assert isinstance(config, dict)
    return config


def verify_compose(service: str, arguments: list[str]) -> None:
    config = check_compose(arguments)
    services = config["services"]
    assert isinstance(services, dict)
    definition = services.get(service)
    if not isinstance(definition, dict):
        raise DisposableServiceError("Expected Compose service is missing.")
    expected = {
        f"{binding['target']}/tcp": int(binding["published"])
        for binding in definition.get("ports", [])
    }

    def inspect(*command: str) -> str:
        return subprocess.check_output(
            ["docker", *command], stderr=subprocess.PIPE, text=True, timeout=10
        ).strip()

    container = inspect("compose", *arguments, "ps", "-q", service)
    if not container or len(container.splitlines()) != 1:
        raise DisposableServiceError("Expected exactly one running Compose container.")
    actual: object = json.loads(
        inspect(
            "container",
            "inspect",
            "--format",
            "{{json .NetworkSettings.Ports}}",
            container,
        )
    )
    validate_bindings(actual, expected, effective=True)
    for port in expected.values():
        validate_listeners(_listeners(port), port)


def _listeners(port: int) -> str:
    result = subprocess.run(
        ["lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fn"],
        capture_output=True,
        text=True,
        check=False,
        timeout=3,
    )
    if result.returncode not in (0, 1) or result.stderr:
        raise DisposableServiceError("Cannot verify the local listener.")
    return result.stdout


def serve_ollama() -> None:
    port = 11434
    if _listeners(port):
        raise DisposableServiceError(
            "Ollama port already in use; existing service left intact."
        )
    env = {**os.environ, "OLLAMA_HOST": f"127.0.0.1:{port}"}
    process = subprocess.Popen(["ollama", "serve"], env=env)
    try:
        deadline = monotonic() + 5
        while not (output := _listeners(port)):
            if process.poll() is not None or monotonic() >= deadline:
                raise DisposableServiceError(
                    "Ollama did not start a verified listener."
                )
            sleep(0.1)
        validate_listeners(output, port)
        if f"p{process.pid}" not in output.splitlines():
            raise DisposableServiceError(
                "The listener does not belong to the launched process."
            )
        if process.wait() != 0:
            raise DisposableServiceError(
                "The development Ollama process exited unsuccessfully."
            )
    finally:
        if process.poll() is None:
            with suppress(ProcessLookupError):
                process.terminate()
            try:
                process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mode", choices=("compose", "compose-verify", "ollama"))
    parser.add_argument("arguments", nargs=argparse.REMAINDER)
    args = parser.parse_args()
    try:
        if args.mode == "compose":
            check_compose(args.arguments)
        elif args.mode == "compose-verify":
            if not args.arguments or args.arguments[0] not in COMPOSE_TARGETS:
                parser.error("Specify the Compose service to verify.")
            verify_compose(args.arguments[0], args.arguments[1:])
        elif not args.arguments:
            serve_ollama()
        else:
            parser.error("The guarded Ollama launcher does not accept overrides.")
    except (
        DisposableServiceError,
        OSError,
        ValueError,
        subprocess.SubprocessError,
    ) as exc:
        message = (
            str(exc)
            if isinstance(exc, DisposableServiceError)
            else "Network preflight failed."
        )
        parser.exit(1, f"{message}\n")


if __name__ == "__main__":
    main()
