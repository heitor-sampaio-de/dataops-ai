import asyncio
import json
from pathlib import Path
from typing import Literal

import httpx
import typer

from apps.cli.eval_agent import evaluate
from apps.cli.holdout import evaluate_holdout
from apps.cli.security import local_address
from dataops_ai.agents.uncertainty_planner import UncertaintyAwarePlanner
from dataops_ai.config.settings import Settings
from dataops_ai.lake.disposable import DisposableServiceError, launch_postgres
from dataops_ai.llm.base import LLMError

app = typer.Typer(no_args_is_help=True, add_completion=False)


@app.command()
def start_disposable_postgres(port: int = 55432) -> None:
    """Start a fresh Phase 6.6 database only after loopback checks."""
    try:
        typer.echo(launch_postgres(port))
    except DisposableServiceError as exc:
        typer.echo(str(exc), err=True)
        raise typer.Exit(1) from None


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


@app.command()
def eval_agent(
    model: str | None = None,
    dataset: Path | None = None,
    suite: str = "tuned",
    uncertainty_aware: bool = False,
) -> None:
    """Evaluate tool routing against an installed local model."""
    if suite not in ("tuned", "holdout"):
        raise typer.BadParameter("Use tuned or holdout.", param_hint="--suite")
    selected: Literal["tuned", "holdout"] = "holdout" if suite == "holdout" else "tuned"
    try:
        settings = Settings()
        report = asyncio.run(
            run_suite(
                selected,
                model or settings.ollama_model,
                dataset,
                settings,
                uncertainty_aware=uncertainty_aware,
            )
        )
    except (OSError, ValueError, LLMError):
        typer.echo(
            "Evaluation could not start. Check the dataset and local model.", err=True
        )
        raise typer.Exit(1) from None
    typer.echo(json.dumps(report, indent=2, ensure_ascii=False))
    if report["errors"]:
        raise typer.Exit(1)


async def run_suite(
    suite: Literal["tuned", "holdout"],
    model: str,
    dataset: Path | None,
    settings: Settings,
    *,
    uncertainty_aware: bool = False,
) -> dict[str, object]:
    if suite == "holdout":
        runner = evaluate_holdout
        default_dataset = Path("tests/evals/agent_tool_routing_holdout.json")
    else:
        runner = evaluate
        default_dataset = Path("tests/evals/agent_tool_routing.json")
    if uncertainty_aware:
        report = await runner(
            model,
            dataset or default_dataset,
            settings,
            planner_factory=UncertaintyAwarePlanner,
        )
        return {**report, "suite": suite, "planner": "uncertainty-aware"}
    report = await runner(model, dataset or default_dataset, settings)
    return {**report, "suite": suite}


def register_playground() -> None:
    from apps.cli.playground import app as playground_app

    app.add_typer(playground_app, name="playground")


register_playground()


def register_lake() -> None:
    from apps.cli.lake import app as lake_app

    app.add_typer(lake_app, name="lake")


register_lake()
