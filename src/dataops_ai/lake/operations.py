"""Host-side storage guard shared by lake workers and readiness."""

from collections.abc import Callable

from dataops_ai.config.settings import Settings
from dataops_ai.lake.preflight import StorageUnavailable, preflight


def require_storage(settings: Settings) -> None:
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
