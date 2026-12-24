"""Add transcript imports

Revision ID: 0002
Revises: 0001
"""

from alembic import op
import sqlalchemy as sa


revision = '0002'
down_revision = '0001'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table('transcripts',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('source_id', sa.String(), nullable=False),
        sa.Column('version', sa.Integer(), nullable=False),
        sa.Column('name', sa.String(), nullable=False),
        sa.Column('format', sa.String(), nullable=False),
        sa.Column('sha256', sa.String(), nullable=False),
        sa.Column('parser_version', sa.Integer(), nullable=False),
        sa.Column('language', sa.String(), nullable=False),
        sa.Column('segment_count', sa.Integer(), nullable=False),
        sa.Column('word_count', sa.Integer(), nullable=False),
        sa.Column('estimated_word_count', sa.Integer(), nullable=False),
        sa.Column('has_overlaps', sa.Boolean(), nullable=False),
        sa.Column('created_at', sa.String(), nullable=False),
        sa.ForeignKeyConstraint(['source_id'], ['sources.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('source_id', 'format', 'sha256', 'parser_version', 'language', name='transcripts_import_identity'),
        sa.UniqueConstraint('source_id', 'version', name='transcripts_source_version')
    )
    op.create_table('transcript_segments',
        sa.Column('id', sa.String(), nullable=False),
        sa.Column('transcript_id', sa.String(), nullable=False),
        sa.Column('ordinal', sa.Integer(), nullable=False),
        sa.Column('text', sa.String(), nullable=False),
        sa.Column('start_ms', sa.Integer(), nullable=False),
        sa.Column('end_ms', sa.Integer(), nullable=False),
        sa.Column('word_count', sa.Integer(), nullable=False),
        sa.Column('estimated_word_count', sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(['transcript_id'], ['transcripts.id'], ),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('transcript_id', 'ordinal', name='transcript_segments_ordinal')
    )
    op.create_table('transcript_words',
        sa.Column('segment_id', sa.String(), nullable=False),
        sa.Column('ordinal', sa.Integer(), nullable=False),
        sa.Column('text', sa.String(), nullable=False),
        sa.Column('start_ms', sa.Integer(), nullable=False),
        sa.Column('end_ms', sa.Integer(), nullable=False),
        sa.Column('quality', sa.String(), nullable=False),
        sa.ForeignKeyConstraint(['segment_id'], ['transcript_segments.id'], ),
        sa.PrimaryKeyConstraint('segment_id', 'ordinal')
    )


def downgrade() -> None:
    op.drop_table('transcript_words')
    op.drop_table('transcript_segments')
    op.drop_table('transcripts')
