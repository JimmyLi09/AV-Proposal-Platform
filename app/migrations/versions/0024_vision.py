"""Vision judgement on source files, file intent, app settings (CR-14, 2026-12-19)

Revision ID: 0024
Revises: 0023
Create Date: 2026-12-19 00:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0024'
down_revision = '0023'
branch_labels = None
depends_on = None


def upgrade() -> None:
    with op.batch_alter_table('source_files') as b:
        b.add_column(sa.Column('vision', sa.JSON(), nullable=True))
        b.add_column(sa.Column('intent', sa.String(10), nullable=True))
    op.create_table(
        'app_settings',
        sa.Column('key', sa.String(40), primary_key=True),
        sa.Column('value', sa.JSON(), nullable=False),
        sa.Column('updated_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('updated_at', sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('app_settings')
    with op.batch_alter_table('source_files') as b:
        b.drop_column('intent')
        b.drop_column('vision')
