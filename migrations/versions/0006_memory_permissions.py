"""Constrain memory queries to a role with grants on the memory tables."""

from alembic import op

revision = "0006_memory_permissions"
down_revision = "0005_incident_memory"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("CREATE ROLE dataops_incident_memory NOLOGIN")
    op.execute("GRANT dataops_incident_memory TO CURRENT_USER")
    op.execute("GRANT USAGE ON SCHEMA public TO dataops_incident_memory")
    op.execute(
        "GRANT SELECT, INSERT, UPDATE, DELETE ON memory_incidents, memory_occurrences "
        "TO dataops_incident_memory"
    )


def downgrade() -> None:
    op.execute(
        "REVOKE ALL ON memory_incidents, memory_occurrences "
        "FROM dataops_incident_memory"
    )
    op.execute("REVOKE USAGE ON SCHEMA public FROM dataops_incident_memory")
    op.execute("REVOKE dataops_incident_memory FROM CURRENT_USER")
    op.execute("DROP ROLE dataops_incident_memory")
