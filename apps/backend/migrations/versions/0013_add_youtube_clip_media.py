"""Retain clean media and timed captions for YouTube clip revisions."""

import sqlalchemy as sa
from alembic import op

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "youtube_clip_media",
        sa.Column("clip_id", sa.String(), sa.ForeignKey("clips.id"), primary_key=True),
        sa.Column("asset_id", sa.String(), sa.ForeignKey("assets.id"), unique=True, nullable=False),
        sa.Column("duration_ms", sa.Integer(), nullable=False),
        sa.Column("cues", sa.JSON(), nullable=False),
        sa.Column("crop_x_expr", sa.String(), nullable=True),
    )


def downgrade() -> None:
    op.drop_table("youtube_clip_media")
    op.execute("DELETE FROM assets WHERE kind = 'segments'")
