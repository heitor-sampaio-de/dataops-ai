import httpx
import typer

from apps.cli.security import local_address
from dataops_ai.config.settings import Settings

app = typer.Typer(no_args_is_help=True, add_completion=False)


def request(method: str, path: str, body: dict[str, str] | None = None) -> None:
    settings = Settings()
    token = settings.api_token.get_secret_value()
    if (
        token
        and settings.api_url.scheme != "https"
        and not local_address(settings.api_url.host)
    ):
        typer.echo("Use an HTTPS API URL for remote bearer authentication.", err=True)
        raise typer.Exit(1)
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        with httpx.Client(
            base_url=str(settings.api_url),
            timeout=httpx.Timeout(settings.llm_timeout_seconds + 10, connect=2.0),
            trust_env=False,
            headers=headers,
            follow_redirects=False,
        ) as client:
            response = client.request(method, path, json=body)
    except httpx.RequestError:
        typer.echo(
            "DataOps API is unreachable or timed out. Check DATAOPS_API_URL.", err=True
        )
        raise typer.Exit(1) from None
    typer.echo(response.text, err=response.is_error)
    if response.is_error:
        raise typer.Exit(1)


@app.command()
def health() -> None:
    """Check whether the API is alive."""
    request("GET", "/health")


@app.command()
def info() -> None:
    """Read basic host information."""
    request("GET", "/v1/system/info")


@app.command()
def tools() -> None:
    """List available tools and their risk levels."""
    request("GET", "/v1/tools")


@app.command()
def ask(message: str) -> None:
    """Ask the DataOps agent a question."""
    request("POST", "/v1/agent/chat", {"message": message})


@app.command()
def security_check() -> None:
    """Validate the local single-node deployment without printing secret values."""
    from pydantic import ValidationError

    from apps.cli.security import checks

    try:
        results = checks(Settings())
    except (ValidationError, OSError):
        typer.echo("FAIL: Invalid or inaccessible deployment configuration.", err=True)
        raise typer.Exit(1) from None
    for label, passed in results.items():
        typer.echo(f"{'PASS' if passed else 'FAIL'}: {label}")
    if not all(results.values()):
        raise typer.Exit(1)
