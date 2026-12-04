"""Recognition wordings: extra label wordings per field, editable and versioned (R2 / R3, 2026-12-04)

Revision ID: 0023
Revises: 0022
Create Date: 2026-12-04 00:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0023'
down_revision = '0022'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'recognition_versions',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_line', sa.String(10), nullable=False),
        sa.Column('version', sa.String(20), nullable=False),
        sa.Column('content', sa.JSON(), nullable=False),
        sa.Column('reason', sa.Text(), nullable=False, server_default=''),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('created_at', sa.DateTime(), nullable=False),
        sa.UniqueConstraint('business_line', 'version'),
    )


def downgrade() -> None:
    op.drop_table('recognition_versions')
