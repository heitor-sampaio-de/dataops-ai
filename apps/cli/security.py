import json
import re
import subprocess
from ipaddress import ip_address
from pathlib import Path

import httpx

from dataops_ai.config.settings import Settings

SENSITIVE_FILE = re.compile(
    r"(?:^|/)(?:\.env(?:\..*)?|\.ssh|\.ollama|\.docker|pgdata|postgres_data|backups"
    r"|\.venv|__pycache__|\.(?:pytest|mypy|ruff)_cache)"
    r"(?:/|$)|(?:^|/)id_(?:rsa|ed25519)[^/]*$|"
    r"\.(?:pem|key|p12|pfx|log|dump|sql\.gz|sqlite\w*|gguf|safetensors|raw)$",
    re.IGNORECASE,
)


def local_address(host: str | None) -> bool:
    try:
        return host == "localhost" or ip_address(host or "").is_loopback
    except ValueError:
        return False


def run_local(*command: str) -> str | None:
    try:
        result = subprocess.run(
            command, capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout if result.returncode == 0 else None


def local_listener(port: int) -> bool:
    output = run_local("lsof", "-nP", f"-iTCP:{port}", "-sTCP:LISTEN", "-Fn")
    listeners = [
        line[1:] for line in (output or "").splitlines() if line.startswith("n")
    ]
    return bool(listeners) and all(
        local_address(address.rpartition(":")[0].strip("[]")) for address in listeners
    )


def clean_git() -> bool:
    tracked = run_local("git", "ls-files", "-z")
    ignored = run_local("git", "check-ignore", ".env")
    return bool(tracked and ignored) and not any(
        SENSITIVE_FILE.search(path)
        for path in (tracked or "").split("\0")
        if path != ".env.example"
    )


def private_serve(port: int) -> bool:
    output = run_local("tailscale", "serve", "status", "--json")
    if not output:
        return False
    try:
        config = json.loads(output)
        targets = [
            handler["Proxy"]
            for web in config.get("Web", {}).values()
            for handler in web.get("Handlers", {}).values()
            if handler.get("Proxy")
        ]
        return (
            not any(config.get("AllowFunnel", {}).values())
            and targets == [f"http://127.0.0.1:{port}"]
            and set(config.get("TCP", {})) == {"443"}
            and config["TCP"]["443"].get("HTTPS") is True
        )
    except (AttributeError, KeyError, TypeError, ValueError):
        return False


def protected_runtime(settings: Settings) -> bool:
    if not local_address(settings.api_host) or not settings.api_auth_enabled:
        return False
    host = f"[{settings.api_host}]" if ":" in settings.api_host else settings.api_host
    base = f"http://{host}:{settings.api_port}"
    try:
        with httpx.Client(base_url=base, timeout=5, trust_env=False) as client:
            unauthenticated = client.get("/v1/status")
            headers = {
                "Authorization": "Bearer " + settings.api_token.get_secret_value()
            }
            authenticated = client.get("/v1/status", headers=headers)
            docs = client.get("/docs", headers=headers)
    except httpx.HTTPError:
        return False
    return unauthenticated.status_code == 401 and (
        authenticated.status_code == 200 and docs.status_code == 404
    )


def checks(settings: Settings) -> dict[str, bool]:
    env_file = Path(".env")
    token = settings.api_token.get_secret_value()
    return {
        "API configured for loopback and authentication": (
            local_address(settings.api_host) and settings.api_auth_enabled
        ),
        "Strong token format configured": bool(
            re.fullmatch(r"(?:[a-fA-F0-9]{64}|[A-Za-z0-9_-]{43,})", token)
            and len(set(token)) >= 12
        ),
        "Tailscale HTTPS uses loopback and Funnel is off": private_serve(
            settings.api_port
        ),
        "API listener restricted to loopback": local_listener(settings.api_port),
        "PostgreSQL listener and target restricted to loopback": (
            local_address(settings.db_host) and local_listener(settings.db_port)
        ),
        "Ollama listener and target restricted to loopback": (
            local_address(settings.ollama_url.host)
            and local_listener(settings.ollama_url.port or 80)
        ),
        "CORS allowlist contains no wildcards": all(
            "*" not in item for item in settings.cors_origins
        ),
        "Public health probes disabled": not settings.api_public_health,
        "FastAPI debug disabled": not __debug_enabled(),
        "Live API authentication and docs restriction": protected_runtime(settings),
        ".env permissions restricted": not env_file.exists()
        or env_file.stat().st_mode & 0o077 == 0,
        "Git excludes known sensitive and runtime files": clean_git(),
    }


def __debug_enabled() -> bool:
    from apps.api.main import app

    return app.debug
