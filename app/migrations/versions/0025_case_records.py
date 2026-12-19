"""Historical cases from the project statistics sheet and approved proposals (CR-16 / CR-20, 2026-12-19)

Revision ID: 0025
Revises: 0024
Create Date: 2026-12-19 00:00:00
"""
from alembic import op
import sqlalchemy as sa


revision = '0025'
down_revision = '0024'
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        'case_records',
        sa.Column('id', sa.Integer(), primary_key=True),
        sa.Column('business_line', sa.String(10), nullable=False, index=True),
        sa.Column('source', sa.String(10), nullable=False),
        sa.Column('sheet', sa.String(60)), sa.Column('status', sa.String(20)), sa.Column('ref_no', sa.String(60)),
        sa.Column('year', sa.Integer()), sa.Column('name', sa.String(300)), sa.Column('client', sa.String(300)),
        sa.Column('address', sa.Text()), sa.Column('width_mm', sa.Double()), sa.Column('height_mm', sa.Double()),
        sa.Column('sqm', sa.Double()), sa.Column('pitch', sa.Double()), sa.Column('cabinet', sa.String(100)),
        sa.Column('modules', sa.Integer()), sa.Column('kw', sa.Double()), sa.Column('power_cable', sa.String(100)),
        sa.Column('data_cable', sa.String(100)), sa.Column('product', sa.String(300)), sa.Column('remarks', sa.Text()),
        sa.Column('proposal_id', sa.Integer(), sa.ForeignKey('proposals.id'), nullable=True),
        sa.Column('imported_by', sa.Integer(), sa.ForeignKey('users.id'), nullable=True),
        sa.Column('imported_from', sa.String(255)),
        sa.Column('imported_at', sa.DateTime(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table('case_records')
