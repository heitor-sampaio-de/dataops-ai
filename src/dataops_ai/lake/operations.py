"""Host-side storage guard shared by lake workers and readiness."""

import os
from collections.abc import Callable

from dataops_ai.config.settings import Settings
from dataops_ai.lake.preflight import StorageUnavailable, preflight


def require_storage(settings: Settings) -> None:
    provider = os.environ.get("DATAOPS_LAKE_BACKEND", "rustfs")
    if provider == "r2":
        from dataops_ai.lake.r2 import qualification_state
        from dataops_ai.resilience import StateUnavailable, read_state

        try:
            state = read_state(qualification_state(settings))
        except StateUnavailable:
            raise StorageUnavailable("R2_CIRCUIT_OPEN", "r2") from None
        if state.maintenance or state.circuit not in ("HEALTHY", "SUSPECT"):
            raise StorageUnavailable("R2_CIRCUIT_OPEN", "r2")
        if state.circuit == "SUSPECT":
            raise StorageUnavailable("R2_UNAVAILABLE", "r2")
        return
    if provider != "rustfs":
        raise StorageUnavailable("storage_configuration_invalid", "external")
    if settings.lake_volume_uuid is None:
        raise StorageUnavailable("volume_identity_unconfigured", "external")
    preflight(settings.lake_volume_uuid, settings.lake_mount)


def guarded_query[T](check: Callable[[], None], query: Callable[[], T]) -> T:
    """Release a materialized query result only after rechecking storage."""
    check()
    result = query()
    check()
    return result


def guarded_publication[T, R](
    check: Callable[[], None],
    stage: Callable[[], T],
    publish: Callable[[T], R],
) -> R:
    """Publish verified staged objects through one catalog transaction.

    The staging callback must not advance a checkpoint or create reader-visible
    references. The catalog callback owns the atomic manifest and checkpoint
    commit. Staged objects from an interrupted batch remain unreferenced.
    """
    check()
    staged = stage()
    check()
    return publish(staged)
