import json
from pathlib import Path
from typing import Annotated
from uuid import UUID

import typer

from dataops_ai.lake.preflight import (
    DEFAULT_MOUNT,
    StorageUnavailable,
    docker_vm_capacity,
    preflight,
)

app = typer.Typer(no_args_is_help=True)


@app.command("preflight")
def check(
    volume_uuid: Annotated[UUID, typer.Option(envvar="DATAOPS_LAKE_VOLUME_UUID")],
    mount: Annotated[Path, typer.Option(envvar="DATAOPS_LAKE_MOUNT")] = DEFAULT_MOUNT,
    docker_vm: bool = True,
) -> None:
    """Validate the mounted encrypted volume before using the lake."""
    try:
        capacities = preflight(volume_uuid, mount)
        if docker_vm:
            capacities.append(docker_vm_capacity())
    except StorageUnavailable as exc:
        typer.echo(json.dumps(exc.diagnostic()), err=True)
        raise typer.Exit(1) from None
    typer.echo(
        json.dumps(
            {
                "status": "warning"
                if any(row.warning for row in capacities)
                else "ready",
                "capacity": [
                    row.model_dump() | {"warning": row.warning} for row in capacities
                ],
            }
        )
    )


@app.command("run-synthetic")
def run_synthetic(
    stage: str,
    start: int = 0,
    stop: int = 100_000,
) -> None:
    """Execute one trusted synthetic worker stage on the Mac host."""
    from dataops_ai.lake.worker import run

    if stage not in ("bronze", "silver", "gold", "quality"):
        raise typer.BadParameter("Choose bronze, silver, gold or quality.")
    try:
        result = run(stage, start, stop)
    except StorageUnavailable as exc:
        typer.echo(json.dumps(exc.diagnostic()), err=True)
        raise typer.Exit(1) from None
    typer.echo(json.dumps(result))


@app.command("start-synthetic-storage")
def start_synthetic_storage(
    runtime_dir: Path,
    volume_uuid: Annotated[UUID, typer.Option(envvar="DATAOPS_LAKE_VOLUME_UUID")],
    mount: Annotated[Path, typer.Option(envvar="DATAOPS_LAKE_MOUNT")] = DEFAULT_MOUNT,
) -> None:
    """Start the preserved local RustFS image for synthetic tests."""
    from dataops_ai.lake.startup import start_storage

    try:
        start_storage(volume_uuid, mount, runtime_dir)
    except StorageUnavailable as exc:
        typer.echo(json.dumps(exc.diagnostic()), err=True)
        raise typer.Exit(1) from None
