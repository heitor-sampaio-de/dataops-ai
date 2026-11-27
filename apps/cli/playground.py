import json
from typing import Any

import psycopg
import typer

from apps.cli.main import request
from dataops_ai.playground import operator

app = typer.Typer(no_args_is_help=True)
failure = typer.Typer(no_args_is_help=True)
app.add_typer(failure, name="failure")


def operator_command(function: Any, *args: Any) -> Any:
    try:
        return function(*args)
    except (ValueError, OSError, psycopg.Error):
        typer.echo(
            "Playground operation failed. Check the configuration and database.",
            err=True,
        )
        raise typer.Exit(1) from None


@app.command()
def setup() -> None:
    operator_command(operator.setup)
    typer.echo("Playground databases and local credentials are ready.")


@app.command()
def status() -> None:
    request("GET", "/v1/playground/status")


@app.command()
def dags() -> None:
    request("GET", "/v1/playground/dags")


@app.command()
def reset() -> None:
    operator_command(operator.reset)
    typer.echo("Synthetic data and failure configuration reset.")


@failure.command("list")
def list_failures() -> None:
    typer.echo(
        json.dumps(
            {
                "supported": {
                    dag: sorted(values) for dag, values in operator.FAILURES.items()
                },
                "active": operator_command(operator.active_failures),
            },
            indent=2,
        )
    )


@failure.command("set")
def set_failure(dag: str, scenario: str) -> None:
    operator_command(operator.set_failure, dag, scenario)
    typer.echo("Failure configured.")


@failure.command()
def clear(dag: str) -> None:
    operator_command(operator.set_failure, dag, None)
    typer.echo("Failure cleared.")
