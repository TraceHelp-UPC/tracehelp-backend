"""Reglas de negocio por workspace en iam_workspace_settings: SLA por prioridad y políticas (US08, T66)

Revision ID: 0015
Revises: 0014
Create Date: 2026-11-27 10:00:00.000000+00:00
"""
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = '0015'
down_revision: str | None = '0014'
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_TABLE = 'iam_workspace_settings'
_SMALLINT_COLUMNS = (
    'sla_critical_hours',
    'sla_high_hours',
    'sla_medium_hours',
    'sla_low_hours',
    'inactivity_release_minutes',
    'auto_close_resolved_hours',
)


def upgrade() -> None:
    # Todas nullable: una fila existente (configuración RAG de US07) hereda los valores por defecto
    for name in _SMALLINT_COLUMNS:
        op.add_column(_TABLE, sa.Column(name, sa.SmallInteger(), nullable=True))
    op.add_column(_TABLE, sa.Column('auto_assignment_enabled', sa.Boolean(), nullable=True))
    op.add_column(_TABLE, sa.Column('rules_updated_at', sa.DateTime(timezone=True), nullable=True))
    op.add_column(_TABLE, sa.Column('rules_updated_by', postgresql.UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        'fk_iam_workspace_settings_rules_updated_by_iam_users',
        _TABLE,
        'iam_users',
        ['rules_updated_by'],
        ['id'],
        ondelete='SET NULL',
    )
    op.create_check_constraint(
        op.f('ck_iam_workspace_settings_sla_hours_range'),
        _TABLE,
        '(sla_critical_hours IS NULL OR sla_critical_hours BETWEEN 1 AND 720) '
        'AND (sla_high_hours IS NULL OR sla_high_hours BETWEEN 1 AND 720) '
        'AND (sla_medium_hours IS NULL OR sla_medium_hours BETWEEN 1 AND 720) '
        'AND (sla_low_hours IS NULL OR sla_low_hours BETWEEN 1 AND 720)',
    )
    op.create_check_constraint(
        op.f('ck_iam_workspace_settings_sla_hours_by_priority'),
        _TABLE,
        'sla_critical_hours IS NULL OR sla_high_hours IS NULL OR sla_medium_hours IS NULL OR sla_low_hours IS NULL '
        'OR (sla_critical_hours <= sla_high_hours AND sla_high_hours <= sla_medium_hours '
        'AND sla_medium_hours <= sla_low_hours)',
    )
    op.create_check_constraint(
        op.f('ck_iam_workspace_settings_inactivity_release_minutes_range'),
        _TABLE,
        'inactivity_release_minutes IS NULL OR inactivity_release_minutes BETWEEN 5 AND 1440',
    )
    op.create_check_constraint(
        op.f('ck_iam_workspace_settings_auto_close_resolved_hours_range'),
        _TABLE,
        'auto_close_resolved_hours IS NULL OR auto_close_resolved_hours BETWEEN 1 AND 720',
    )


def downgrade() -> None:
    for name in (
        'auto_close_resolved_hours_range',
        'inactivity_release_minutes_range',
        'sla_hours_by_priority',
        'sla_hours_range',
    ):
        op.drop_constraint(op.f(f'ck_iam_workspace_settings_{name}'), _TABLE, type_='check')
    op.drop_constraint('fk_iam_workspace_settings_rules_updated_by_iam_users', _TABLE, type_='foreignkey')
    op.drop_column(_TABLE, 'rules_updated_by')
    op.drop_column(_TABLE, 'rules_updated_at')
    op.drop_column(_TABLE, 'auto_assignment_enabled')
    for name in reversed(_SMALLINT_COLUMNS):
        op.drop_column(_TABLE, name)
