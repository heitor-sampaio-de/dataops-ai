"""Add application-owned incident groups and deduplicated occurrences."""

import sqlalchemy as sa
from alembic import op

revision = "0005_incident_memory"
down_revision = "0004_investigation_chat"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "memory_incidents",
        sa.Column("id", sa.Uuid(), primary_key=True),
        sa.Column("environment", sa.String(48), nullable=False),
        sa.Column("source", sa.String(16), nullable=False),
        sa.Column("dag_id", sa.String(64), nullable=False),
        sa.Column("task_id", sa.String(250), nullable=False),
        sa.Column("category", sa.String(48), nullable=False),
        sa.Column("signature", sa.String(240), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False, unique=True),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("confirmed_cause", sa.String(48)),
        sa.Column("resolution", sa.String(48)),
        sa.Column("confirmed_at", sa.DateTime(timezone=True)),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
    )
    op.create_index(
        "ix_memory_signature",
        "memory_incidents",
        ["environment", "source", "version", "signature"],
    )
    op.create_table(
        "memory_occurrences",
        sa.Column("execution_key", sa.String(64), primary_key=True),
        sa.Column("incident_id", sa.Uuid(), nullable=False),
        sa.Column("investigation_id", sa.Uuid()),
        sa.Column("run_id", sa.String(250), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("confidence", sa.String(12), nullable=False),
        sa.Column("status", sa.String(12), nullable=False),
        sa.Column("model", sa.String(255)),
        sa.Column("investigation_version", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["incident_id"], ["memory_incidents.id"], ondelete="CASCADE"
        ),
        sa.ForeignKeyConstraint(
            ["investigation_id"], ["investigations.id"], ondelete="SET NULL"
        ),
    )
    op.create_index(
        "ix_memory_occurrences_incident_id", "memory_occurrences", ["incident_id"]
    )
    op.create_index(
        "ix_memory_occurrences_observed_at", "memory_occurrences", ["observed_at"]
    )


def downgrade() -> None:
    op.drop_table("memory_occurrences")
    op.drop_table("memory_incidents")
