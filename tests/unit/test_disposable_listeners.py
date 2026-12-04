import subprocess
from collections.abc import Callable
from contextlib import closing
from socket import AF_INET

import pytest

from apps.api.disposable import bind_loopback
from apps.cli.development_network import validate_compose
from dataops_ai.lake import disposable
from dataops_ai.lake.disposable import (
    DisposableServiceError,
    validate_bindings,
    validate_listeners,
)


@pytest.mark.parametrize("host", ["", "0.0.0.0", "::", "::1", "192.0.2.1"])
def test_rejects_public_and_unintended_ipv6_bindings(host: str) -> None:
    mapping = {"5432/tcp": [{"HostIp": host, "HostPort": "55432"}]}
    with pytest.raises(DisposableServiceError, match="loopback"):
        validate_bindings(mapping, {"5432/tcp": 55432}, effective=False)


@pytest.mark.parametrize("name", ["*:55432", "[::]:55432", "[::1]:55432"])
def test_rejects_unintended_effective_listeners(name: str) -> None:
    with pytest.raises(DisposableServiceError, match="listener"):
        validate_listeners(f"p101\nn127.0.0.1:55432\nn{name}\n", 55432)


def test_accepts_exact_port_and_no_additional_listeners() -> None:
    mapping = {
        "5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "55432"}],
        "8080/tcp": None,
    }
    validate_bindings(mapping, {"5432/tcp": 55432}, effective=True)
    validate_listeners("p101\nn127.0.0.1:55432\n", 55432)


def test_disposable_api_socket_is_ipv4_loopback() -> None:
    with closing(bind_loopback(0)) as listener:
        assert listener.family == AF_INET
        assert listener.getsockname()[0] == "127.0.0.1"


def test_wildcard_create_is_rejected_before_start(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    commands: list[tuple[str, ...]] = []
    identity = "a" * 64

    def docker(*arguments: str) -> str:
        commands.append(arguments)
        responses = {
            "{{json .HostConfig.NetworkMode}}": '"bridge"',
            "{{json .HostConfig.PublishAllPorts}}": "false",
            "{{json .HostConfig.PortBindings}}": (
                '{"5432/tcp":[{"HostIp":"0.0.0.0","HostPort":"55432"}]}'
            ),
        }
        if arguments[0] == "create":
            return identity
        return responses.get(arguments[-2], "")

    monkeypatch.setattr(disposable, "_docker", docker)
    launch: Callable[[list[str], str, dict[str, int]], str] = disposable.launch
    with pytest.raises(DisposableServiceError):
        launch([], "test", {"5432/tcp": 55432})
    assert not any(command[0] == "start" for command in commands)
    assert commands[-1] == ("rm", "-f", "-v", identity)


def compose_config() -> dict[str, object]:
    return {
        "services": {
            "postgres": {
                "ports": [
                    {"target": 5432, "published": "55432", "host_ip": "127.0.0.1"}
                ]
            },
            "airflow": {
                "ports": [{"target": 8080, "published": "8081", "host_ip": "127.0.0.1"}]
            },
        },
        "networks": {"default": {"driver": "bridge"}},
    }


def test_compose_accepts_explicit_loopback() -> None:
    validate_compose(compose_config())


@pytest.mark.parametrize(
    "override",
    [
        {"network_mode": "host"},
        {"ports": [{"target": 8080, "published": "8081"}]},
        {"ports": [{"target": 8080, "published": "8081", "host_ip": "::"}]},
        {"ports": [{"target": 8080, "published": "8081", "host_ip": "0.0.0.0"}]},
        {"ports": [{"target": 5555, "published": "5555", "host_ip": "127.0.0.1"}]},
    ],
)
def test_unsafe_compose_override_rejected(override: dict[str, object]) -> None:
    config = compose_config()
    services = config["services"]
    assert isinstance(services, dict)
    services["airflow"].update(override)
    with pytest.raises(DisposableServiceError):
        validate_compose(config)


def test_unexpected_post_start_listener_removes_only_created_container(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from subprocess import CompletedProcess

    identity = "b" * 64
    commands: list[tuple[str, ...]] = []

    def docker(*arguments: str) -> str:
        commands.append(arguments)
        return identity if arguments[0] == "create" else ""

    def inspect(container: str, field: str) -> object:
        assert container == identity
        if "NetworkMode" in field:
            return "bridge"
        if "PublishAllPorts" in field:
            return False
        return {"5432/tcp": [{"HostIp": "127.0.0.1", "HostPort": "55432"}]}

    monkeypatch.setattr(disposable, "_docker", docker)
    monkeypatch.setattr(disposable, "_inspect", inspect)
    monkeypatch.setattr(
        subprocess,
        "run",
        lambda *args, **kwargs: CompletedProcess(args, 0, "p123\nn*:55432\n", ""),
    )
    with pytest.raises(DisposableServiceError, match="effective listener"):
        disposable.launch([], "test", {"5432/tcp": 55432})
    assert ("start", identity) in commands
    assert commands[-1] == ("rm", "-f", "-v", identity)
