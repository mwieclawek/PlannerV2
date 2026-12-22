"""add user token_version, availability deadline config and reminder log

Revision ID: 20261221_hardening_deadline
Revises: 20261114_worker_job_table
Create Date: 2026-12-21 20:15:00

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '20261221_hardening_deadline'
down_revision: Union[str, None] = '20261114_worker_job_table'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    tables = inspector.get_table_names()

    if 'user' in tables:
        user_cols = {c['name'] for c in inspector.get_columns('user')}
        if 'token_version' not in user_cols:
            op.add_column(
                'user',
                sa.Column('token_version', sa.Integer(), nullable=False, server_default='0'),
            )

    if 'restaurantconfig' in tables:
        rc_cols = {c['name'] for c in inspector.get_columns('restaurantconfig')}
        if 'availability_deadline_enabled' not in rc_cols:
            op.add_column(
                'restaurantconfig',
                sa.Column('availability_deadline_enabled', sa.Boolean(), nullable=False, server_default=sa.false()),
            )
        if 'availability_deadline_day' not in rc_cols:
            op.add_column(
                'restaurantconfig',
                sa.Column('availability_deadline_day', sa.Integer(), nullable=False, server_default='2'),
            )
        if 'availability_deadline_time' not in rc_cols:
            op.add_column(
                'restaurantconfig',
                sa.Column('availability_deadline_time', sa.String(), nullable=False, server_default='20:00'),
            )
        if 'availability_auto_reminder_enabled' not in rc_cols:
            op.add_column(
                'restaurantconfig',
                sa.Column('availability_auto_reminder_enabled', sa.Boolean(), nullable=False, server_default=sa.false()),
            )
        if 'availability_reminder_hours_before' not in rc_cols:
            op.add_column(
                'restaurantconfig',
                sa.Column('availability_reminder_hours_before', sa.Integer(), nullable=False, server_default='24'),
            )

    if 'availability_reminder_log' not in tables:
        op.create_table(
            'availability_reminder_log',
            sa.Column('id', sa.Uuid(), nullable=False),
            sa.Column('tenant_id', sa.Integer(), nullable=False),
            sa.Column('week_start', sa.Date(), nullable=False),
            sa.Column('reminder_type', sa.String(length=16), nullable=False),
            sa.Column('sent_count', sa.Integer(), nullable=False, server_default='0'),
            sa.Column('sent_at', sa.DateTime(), nullable=False),
            sa.ForeignKeyConstraint(['tenant_id'], ['restaurantconfig.id']),
            sa.PrimaryKeyConstraint('id'),
            sa.UniqueConstraint('tenant_id', 'week_start', 'reminder_type', name='uq_avail_reminder_tenant_week_type'),
        )
        op.create_index('ix_availability_reminder_log_tenant_id', 'availability_reminder_log', ['tenant_id'], unique=False)
        op.create_index('ix_availability_reminder_log_week_start', 'availability_reminder_log', ['week_start'], unique=False)


def downgrade() -> None:
    conn = op.get_bind()
    inspector = sa.inspect(conn)
    tables = inspector.get_table_names()

    if 'availability_reminder_log' in tables:
        op.drop_table('availability_reminder_log')

    if 'restaurantconfig' in tables:
        rc_cols = {c['name'] for c in inspector.get_columns('restaurantconfig')}
        for col in (
            'availability_reminder_hours_before',
            'availability_auto_reminder_enabled',
            'availability_deadline_time',
            'availability_deadline_day',
            'availability_deadline_enabled',
        ):
            if col in rc_cols:
                op.drop_column('restaurantconfig', col)

    if 'user' in tables:
        user_cols = {c['name'] for c in inspector.get_columns('user')}
        if 'token_version' in user_cols:
            op.drop_column('user', 'token_version')
