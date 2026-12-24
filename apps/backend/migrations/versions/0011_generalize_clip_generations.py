"""Allow generation receipts for any local media source.

Revision ID: 0011
Revises: 0010
"""

import sqlalchemy as sa
from alembic import op

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def create_receipts(table: str, source: str) -> None:
    op.create_table(
        table,
        sa.Column("id", sa.String(), primary_key=True),
        sa.Column("source_id", sa.String(), sa.ForeignKey(source), nullable=False),
        sa.Column("request", sa.JSON(), nullable=False),
        sa.Column("export_ids", sa.JSON(), nullable=False),
    )
    op.create_index(f"ix_{table}_source_id", table, ["source_id"])


def upgrade() -> None:
    create_receipts("clip_generations", "sources.id")
    op.execute("""INSERT INTO clip_generations (id, source_id, request, export_ids)
                  SELECT id, source_id, request, export_ids FROM youtube_generations""")
    op.drop_table("youtube_generations")


def downgrade() -> None:
    bind = op.get_bind()
    local_receipt = bind.execute(sa.text("""SELECT 1 FROM clip_generations
        LEFT JOIN youtube_sources USING (source_id)
        WHERE youtube_sources.source_id IS NULL LIMIT 1""")).scalar()
    if local_receipt:
        raise RuntimeError("Local clip generation receipts require revision 0011.")
    create_receipts("youtube_generations", "youtube_sources.source_id")
    op.execute("""INSERT INTO youtube_generations (id, source_id, request, export_ids)
                  SELECT id, source_id, request, export_ids FROM clip_generations""")
    op.drop_table("clip_generations")
