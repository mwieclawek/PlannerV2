"""add user_preferences and recurring_availability tables

Revision ID: 20261223_employee_prefs
Revises: 20261221_hardening_deadline
Create Date: 2026-12-23 01:50:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '20261223_employee_prefs'
down_revision: Union[str, None] = '20261221_hardening_deadline'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    tables = inspector.get_table_names()

    if 'user_preferences' not in tables:
        op.create_table(
            'user_preferences',
            sa.Column('user_id', sa.Uuid(), nullable=False),
            sa.Column('tenant_id', sa.Integer(), nullable=True),
            sa.Column('gcal_title_template', sa.String(length=120), nullable=False, server_default='{rola} - {restauracja}'),
            sa.Column('gcal_include_role', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('gcal_include_shift_name', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('gcal_include_restaurant_name', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('gcal_include_hours', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('gcal_include_coworkers', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('gcal_include_address', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('gcal_reminder_minutes', sa.Integer(), nullable=True),
            sa.Column('default_schedule_scope', sa.String(length=16), nullable=False, server_default='my'),
            sa.Column('default_team_view_mode', sa.String(length=16), nullable=False, server_default='grid'),
            sa.Column('default_start_tab', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('auto_fill_availability_from_template', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('use_template_as_solver_fallback', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('notify_schedule_published', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('notify_shift_changes', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('notify_giveaways', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('notify_leaves', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('notify_availability_reminders', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('notify_announcements', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('notify_attendance', sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column('prefer_longer_shifts', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('prefer_role_order', sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column('preferred_role_ids_json', sa.String(), nullable=False, server_default='[]'),
            sa.Column('updated_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(['tenant_id'], ['restaurantconfig.id']),
            sa.ForeignKeyConstraint(['user_id'], ['user.id']),
            sa.PrimaryKeyConstraint('user_id'),
        )
        op.create_index('ix_user_preferences_tenant_id', 'user_preferences', ['tenant_id'], unique=False)

    if 'recurring_availability' not in tables:
        op.create_table(
            'recurring_availability',
            sa.Column('id', sa.Uuid(), nullable=False),
            sa.Column('user_id', sa.Uuid(), nullable=False),
            sa.Column('day_of_week', sa.Integer(), nullable=False),
            sa.Column('shift_def_id', sa.Integer(), nullable=False),
            sa.Column('status', sa.String(), nullable=False),
            sa.ForeignKeyConstraint(['shift_def_id'], ['shiftdefinition.id']),
            sa.ForeignKeyConstraint(['user_id'], ['user.id']),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('user_id', 'day_of_week', 'shift_def_id', name='uq_recurring_avail_user_day_shift'),
        )
        op.create_index('ix_recurring_availability_user_id', 'recurring_availability', ['user_id'], unique=False)
        op.create_index('ix_recurring_availability_day_of_week', 'recurring_availability', ['day_of_week'], unique=False)


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    tables = inspector.get_table_names()

    if 'recurring_availability' in tables:
        op.drop_table('recurring_availability')
    if 'user_preferences' in tables:
        op.drop_table('user_preferences')
