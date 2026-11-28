"""Tabla analytics_knowledge_gaps para la detección de brechas de conocimiento (US22, T100)

Revision ID: 0016
Revises: 0015
Create Date: 2026-11-27 12:00:00.000000+00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0016'
down_revision: str | None = '0015'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'analytics_knowledge_gaps',
        sa.Column('id', postgresql.UUID(as_uuid=True), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('workspace_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('topic_key', sa.String(length=160), nullable=False),
        sa.Column('category', sa.String(length=40), nullable=False),
        sa.Column('keyword', sa.String(length=80), nullable=True),
        sa.Column('label', sa.String(length=200), nullable=False),
        sa.Column('occurrences', sa.Integer(), server_default=sa.text('0'), nullable=False),
        sa.Column('avg_best_score', sa.Float(), nullable=True),
        sa.Column('min_best_score', sa.Float(), nullable=True),
        sa.Column('sample_tickets', postgresql.JSONB(astext_type=sa.Text()), server_default=sa.text("'[]'::jsonb"), nullable=False),
        sa.Column('first_seen_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('last_seen_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('is_candidate', sa.Boolean(), server_default=sa.text('false'), nullable=False),
        sa.Column('status', sa.String(length=20), server_default=sa.text("'OPEN'"), nullable=False),
        sa.Column('status_note', sa.String(length=500), nullable=True),
        sa.Column('status_changed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('status_changed_by', postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column('analyzed_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint("status IN ('OPEN','DOCUMENTED','DISMISSED')", name=op.f('ck_analytics_knowledge_gaps_status')),
        sa.CheckConstraint('occurrences >= 0', name=op.f('ck_analytics_knowledge_gaps_occurrences_non_negative')),
        sa.ForeignKeyConstraint(
            ['workspace_id'], ['iam_workspaces.id'],
            name=op.f('fk_analytics_knowledge_gaps_workspace_id_iam_workspaces'), ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['status_changed_by'], ['iam_users.id'],
            name=op.f('fk_analytics_knowledge_gaps_status_changed_by_iam_users'), ondelete='SET NULL',
        ),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_analytics_knowledge_gaps')),
        sa.UniqueConstraint('workspace_id', 'topic_key', name='uq_analytics_knowledge_gaps_workspace_topic'),
    )
    op.create_index(
        'ix_analytics_knowledge_gaps_workspace_rank',
        'analytics_knowledge_gaps',
        ['workspace_id', 'is_candidate', 'occurrences'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index('ix_analytics_knowledge_gaps_workspace_rank', table_name='analytics_knowledge_gaps')
    op.drop_table('analytics_knowledge_gaps')
