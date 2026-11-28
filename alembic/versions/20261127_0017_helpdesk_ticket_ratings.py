"""Tabla helpdesk_ticket_ratings: calificación 1-5 y confirmación del colaborador (US18, T88)

Revision ID: 0017
Revises: 0016
Create Date: 2026-11-27 15:00:00.000000+00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0017'
down_revision: str | None = '0016'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        'helpdesk_ticket_ratings',
        sa.Column('id', postgresql.UUID(as_uuid=True), server_default=sa.text('gen_random_uuid()'), nullable=False),
        sa.Column('ticket_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('workspace_id', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('rated_by', postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column('stars', sa.SmallInteger(), nullable=False),
        sa.Column('comment', sa.String(length=1000), nullable=True),
        sa.Column('outcome', sa.String(length=20), nullable=False),
        sa.Column('resolved_at', sa.DateTime(timezone=True), nullable=True),
        sa.Column('created_at', sa.DateTime(timezone=True), server_default=sa.text('now()'), nullable=False),
        sa.CheckConstraint('stars BETWEEN 1 AND 5', name=op.f('ck_helpdesk_ticket_ratings_stars_range')),
        sa.CheckConstraint("outcome IN ('CLOSED','REOPENED')", name=op.f('ck_helpdesk_ticket_ratings_outcome')),
        sa.ForeignKeyConstraint(
            ['ticket_id'], ['helpdesk_tickets.id'],
            name=op.f('fk_helpdesk_ticket_ratings_ticket_id_helpdesk_tickets'), ondelete='CASCADE',
        ),
        sa.ForeignKeyConstraint(
            ['workspace_id'], ['iam_workspaces.id'], name=op.f('fk_helpdesk_ticket_ratings_workspace_id_iam_workspaces'),
        ),
        sa.ForeignKeyConstraint(['rated_by'], ['iam_users.id'], name=op.f('fk_helpdesk_ticket_ratings_rated_by_iam_users')),
        sa.PrimaryKeyConstraint('id', name=op.f('pk_helpdesk_ticket_ratings')),
    )
    op.create_index('ix_helpdesk_ticket_ratings_ticket_id', 'helpdesk_ticket_ratings', ['ticket_id'], unique=False)
    op.create_index(
        'ix_helpdesk_ticket_ratings_workspace_created', 'helpdesk_ticket_ratings', ['workspace_id', 'created_at'],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index('ix_helpdesk_ticket_ratings_workspace_created', table_name='helpdesk_ticket_ratings')
    op.drop_index('ix_helpdesk_ticket_ratings_ticket_id', table_name='helpdesk_ticket_ratings')
    op.drop_table('helpdesk_ticket_ratings')
