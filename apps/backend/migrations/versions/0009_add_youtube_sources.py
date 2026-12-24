"""Add YouTube sources.

Revision ID: 0009
Revises: 0008
"""

from alembic import op
import sqlalchemy as sa


revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "youtube_sources",
        sa.Column("source_id", sa.String(), sa.ForeignKey("sources.id"), primary_key=True),
        sa.Column("video_id", sa.String(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("youtube_sources")
