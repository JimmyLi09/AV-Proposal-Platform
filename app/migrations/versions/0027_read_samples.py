"""Reading-sample library with correct answers and re-run results (CR-19, 2026-12-19)

Revision ID: 0027
Revises: 0026
Create Date: 2026-12-19 00:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0027'
down_revision = '0026'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'read_samples',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_line', sa.String(10), nullable=False, index=True),
        sa.Column('filename', sa.String(255), nullable=False),
        sa.Column('file_type', sa.String(10), nullable=False),
        sa.Column('kind', sa.String(20), nullable=False),
        sa.Column('stored_path', sa.String(500), nullable=False),
        sa.Column('answer', sa.JSON(), nullable=False),
        sa.Column('source_file_id', sa.Integer(), sa.ForeignKey('source_files.id')),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )
    op.create_table(
        'sample_runs',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_line', sa.String(10), nullable=False, index=True),
        sa.Column('trigger', sa.String(20), nullable=False),
        sa.Column('version', sa.String(40)),
        sa.Column('model', sa.String(100)),
        sa.Column('results', sa.JSON(), nullable=False),
        sa.Column('summary', sa.JSON(), nullable=False),
        sa.Column('created_by', sa.Integer(), sa.ForeignKey('users.id')),
        sa.Column('created_at', sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('sample_runs')
    op.drop_table('read_samples')
