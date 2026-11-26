import asyncio
import os

import pytest
from sqlalchemy import inspect

from dataops_ai.config.settings import Settings
from dataops_ai.db.session import create_engine, database_readiness


@pytest.mark.postgres
@pytest.mark.skipif(
    os.getenv("DATAOPS_TEST_POSTGRES") != "1",
    reason="Set DATAOPS_TEST_POSTGRES=1 after migrating a local development database",
)
def test_postgres_connectivity_and_schema() -> None:
    async def run() -> None:
        engine = create_engine(Settings())
        try:
            assert await database_readiness(engine) == "ok"
            async with engine.connect() as connection:
                tables = await connection.run_sync(
                    lambda conn: inspect(conn).get_table_names()
                )
            assert {"agent_runs", "incidents", "approval_requests"} <= set(tables)
        finally:
            await engine.dispose()

    asyncio.run(run())
