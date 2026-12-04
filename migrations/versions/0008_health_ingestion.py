"""Add synthetic mobile health enrollment and durable batch acceptance."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0008_health_ingestion"
down_revision = "0007_lake_catalog"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "health_enrollment_challenges",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("code_verifier", sa.String(64), nullable=False, unique=True),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True)),
        sa.Column("failed_attempts", sa.Integer, nullable=False, server_default="0"),
        sa.Column("datasets", JSONB, nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_health_enrollment_challenges_expires_at",
        "health_enrollment_challenges",
        ["expires_at"],
    )
    op.create_table(
        "health_devices",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("display_name", sa.String(80), nullable=False),
        sa.Column("credential_verifier", sa.String(64), nullable=False, unique=True),
        sa.Column("credential_expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("datasets", JSONB, nullable=False),
        sa.Column(
            "synthetic_only", sa.Boolean, nullable=False, server_default=sa.true()
        ),
        sa.Column("revoked_at", sa.DateTime(timezone=True)),
        sa.Column("last_seen_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_table(
        "health_batches",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "device_id",
            UUID(as_uuid=True),
            sa.ForeignKey("health_devices.id", ondelete="RESTRICT"),
            nullable=False,
        ),
        sa.Column("batch_id", sa.String(64), nullable=False),
        sa.Column("dataset", sa.String(64), nullable=False),
        sa.Column("payload_sha256", sa.String(64), nullable=False),
        sa.Column("record_count", sa.Integer, nullable=False),
        sa.Column("payload", JSONB, nullable=False),
        sa.Column("status", sa.String(16), nullable=False, server_default="accepted"),
        sa.Column("correlation_id", UUID(as_uuid=True), nullable=False),
        sa.Column(
            "accepted_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("processed_at", sa.DateTime(timezone=True)),
        sa.Column("publication_cursor", sa.BigInteger),
        sa.CheckConstraint(
            "status IN ('accepted','bronze','silver','gold','rejected','quarantined')",
            name="ck_health_batch_status",
        ),
        sa.UniqueConstraint("device_id", "batch_id", name="uq_health_device_batch"),
    )
    op.create_index("ix_health_batches_device_id", "health_batches", ["device_id"])
    op.create_table(
        "health_audit_events",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "device_id",
            UUID(as_uuid=True),
            sa.ForeignKey("health_devices.id", ondelete="SET NULL"),
        ),
        sa.Column("event_type", sa.String(48), nullable=False),
        sa.Column("outcome", sa.String(16), nullable=False),
        sa.Column("correlation_id", UUID(as_uuid=True)),
        sa.Column(
            "occurred_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
    )
    op.create_index(
        "ix_health_audit_events_device_id", "health_audit_events", ["device_id"]
    )
    op.create_index(
        "ix_health_audit_events_occurred_at", "health_audit_events", ["occurred_at"]
    )


def downgrade() -> None:
    op.drop_table("health_audit_events")
    op.drop_table("health_batches")
    op.drop_table("health_devices")
    op.drop_table("health_enrollment_challenges")
