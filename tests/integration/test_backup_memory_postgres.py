import asyncio
import os

import pytest
from sqlalchemy import create_engine, func, select

from dataops_ai.config.settings import Settings
from dataops_ai.db.models import MemoryIncident, MemoryOccurrence
from dataops_ai.lake.independent_backup import _record_failure
from dataops_ai.lake.preflight import StorageUnavailable

pytestmark = [
    pytest.mark.postgres,
    pytest.mark.skipif(
        os.getenv("DATAOPS_TEST_POSTGRES") != "1",
        reason="Requires a migrated disposable PostgreSQL database",
    ),
]


def test_backup_rca_and_incident_recurrence() -> None:
    cfg = Settings(memory_enabled=True)
    failure = StorageUnavailable("BACKUP_DATABASE_DUMP_FAILED", "backup")
    for _ in range(2):
        asyncio.run(_record_failure(cfg, failure))
    engine = create_engine(cfg.database_url, hide_parameters=True)
    try:
        with engine.connect() as conn:
            incident = conn.scalar(
                select(MemoryIncident.id).where(
                    MemoryIncident.dag_id == "dataops_independent_backup"
                )
            )
            assert incident is not None
            assert (
                conn.scalar(
                    select(func.count())
                    .select_from(MemoryOccurrence)
                    .where(MemoryOccurrence.incident_id == incident)
                )
                == 2
            )
    finally:
        engine.dispose()
