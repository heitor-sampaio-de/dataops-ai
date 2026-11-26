import httpx
import typer

from dataops_ai.config.settings import Settings

app = typer.Typer(no_args_is_help=True, add_completion=False)


def request(method: str, path: str, body: dict[str, str] | None = None) -> None:
    settings = Settings()
    try:
        with httpx.Client(
            base_url=str(settings.api_url),
            timeout=httpx.Timeout(settings.llm_timeout_seconds + 10, connect=2.0),
            trust_env=False,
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
