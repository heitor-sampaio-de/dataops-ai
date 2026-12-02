from alembic import context
from sqlalchemy import create_engine, pool

from dataops_ai.config.settings import Settings
from dataops_ai.db.models import Base
from dataops_ai.lake.catalog import metadata as lake_metadata

url = Settings().database_url

if context.is_offline_mode():
    context.configure(
        url=url, target_metadata=[Base.metadata, lake_metadata], literal_binds=True
    )
    with context.begin_transaction():
        context.run_migrations()
else:
    engine = create_engine(
        url, poolclass=pool.NullPool, connect_args={"connect_timeout": 3}
    )
    try:
        with engine.connect() as connection:
            context.configure(
                connection=connection, target_metadata=[Base.metadata, lake_metadata]
            )
            with context.begin_transaction():
                context.run_migrations()
    finally:
        engine.dispose()
