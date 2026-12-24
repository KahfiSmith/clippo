"""Record idempotent YouTube clip generations.

Revision ID: 0010
Revises: 0009
"""

import sqlalchemy as sa
from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "youtube_generations",
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("source_id", sa.String(), sa.ForeignKey("youtube_sources.source_id"), nullable=False),
        sa.Column("request", sa.JSON(), nullable=False),
        sa.Column("export_ids", sa.JSON(), nullable=False),
    )
    op.create_index("ix_youtube_generations_source_id", "youtube_generations", ["source_id"])


def downgrade() -> None:
    op.drop_table("youtube_generations")
