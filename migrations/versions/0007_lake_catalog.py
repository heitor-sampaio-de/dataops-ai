"""Add the synthetic Data Lake catalog."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB

revision = "0007_lake_catalog"
down_revision = "0006_memory_permissions"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "lake_datasets",
        sa.Column("name", sa.String(64), primary_key=True),
        sa.Column("layer", sa.String(16), nullable=False),
        sa.Column("fresh_at", sa.DateTime(timezone=True)),
    )
    op.create_table(
        "lake_schemas",
        sa.Column(
            "dataset",
            sa.String(64),
            sa.ForeignKey("lake_datasets.name"),
            primary_key=True,
        ),
        sa.Column("version", sa.Integer, primary_key=True),
        sa.Column("definition", JSONB, nullable=False),
    )
    op.create_table(
        "lake_checkpoints",
        sa.Column(
            "dataset",
            sa.String(64),
            sa.ForeignKey("lake_datasets.name"),
            primary_key=True,
        ),
        sa.Column("cursor", sa.BigInteger, nullable=False),
        sa.Column("watermark", sa.BigInteger, nullable=False),
    )
    op.create_table(
        "lake_manifests",
        sa.Column(
            "dataset",
            sa.String(64),
            sa.ForeignKey("lake_datasets.name"),
            primary_key=True,
        ),
        sa.Column("batch", sa.String(64), primary_key=True),
        sa.Column("schema_version", sa.Integer, nullable=False),
        sa.Column("partition", sa.String(32), nullable=False),
        sa.Column("objects", JSONB, nullable=False),
        sa.Column("quality", JSONB, nullable=False),
        sa.Column("parents", JSONB, nullable=False),
        sa.Column("published_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cursor", sa.BigInteger, nullable=False),
        sa.UniqueConstraint("dataset", "cursor"),
    )
    op.create_table(
        "lake_runs",
        sa.Column("id", sa.String(36), primary_key=True),
        sa.Column("dataset", sa.String(64), nullable=False),
        sa.Column("status", sa.String(24), nullable=False),
        sa.Column("code", sa.String(64)),
        sa.Column("recorded_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    for name in (
        "lake_runs",
        "lake_manifests",
        "lake_checkpoints",
        "lake_schemas",
        "lake_datasets",
    ):
        op.drop_table(name)
