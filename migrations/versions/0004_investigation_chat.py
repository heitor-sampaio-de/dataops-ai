"""Persist normalized investigation presentation with chat messages."""

import sqlalchemy as sa
from alembic import op

revision = "0004_investigation_chat"
down_revision = "0003_investigations"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("chat_messages", sa.Column("investigation", sa.JSON(), nullable=True))


def downgrade() -> None:
    op.drop_column("chat_messages", "investigation")
