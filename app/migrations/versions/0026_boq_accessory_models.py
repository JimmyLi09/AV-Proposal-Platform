"""BOQ writes accessory models from the product library (CR-18, 2026-12-19)

Revision ID: 0026
Revises: 0025
Create Date: 2026-12-19 00:00:00
"""
import re

from alembic import op
import sqlalchemy as sa

from app.models import utcnow
from app.templates import accessories

revision = '0026'
down_revision = '0025'
branch_labels = None
depends_on = None

REASON = "CR-18：BOQ 写出辅材型号（产品库里有线材、配电箱、播控电脑、钢结构时）（升级时自动生成，其它不变）"


def upgrade() -> None:
    # 旧版本不改，在最新的 LED 模板上另存一个新版本；方案升级模板后才用上
    t = sa.table('template_versions', sa.column('id', sa.Integer), sa.column('business_line', sa.String),
                 sa.column('version', sa.String), sa.column('content', sa.JSON), sa.column('reason', sa.Text),
                 sa.column('created_by', sa.Integer), sa.column('created_at', sa.DateTime))
    conn = op.get_bind()
    last = conn.execute(sa.select(t).where(t.c.business_line == "LED").order_by(t.c.id.desc())).first()
    if last is None or (content := accessories.apply(last.content)) is None:
        return
    major, minor = map(int, re.fullmatch(r"v(\d+)\.(\d+)", last.version).groups())
    conn.execute(t.insert().values(business_line="LED", version=f"v{major}.{minor + 1}", content=content, reason=REASON,
                                   created_by=None, created_at=utcnow()))


def downgrade() -> None:
    pass
