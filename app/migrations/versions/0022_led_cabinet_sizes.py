"""2026-11-30: LED cabinet sizes can be combined freely (company standard sizes)

Revision ID: 0022
Revises: 0021
Create Date: 2026-11-30 00:00:00
"""
import json
import re
from pathlib import Path

from alembic import op
import sqlalchemy as sa

from app.models import utcnow


revision = '0022'
down_revision = '0021'
branch_labels = None
depends_on = None

SEED = Path(__file__).resolve().parents[2] / "rules" / "seed" / "led.json"
REASON = "箱体尺寸可自由组合（公司标准尺寸）（升级时自动生成，算式和其它参数不变）"


def upgrade() -> None:
    # 2026-11-30 Jimmy：箱体宽、高都可以用 640×480、640×640、320×480、320×640 等自由组合。旧版本不改，在最新的 LED 版本上另存一个新版本
    params = [p for p in json.loads(SEED.read_text(encoding="utf-8"))["params"] if p["name"] == "standard_cabinet_sizes"]
    sets = sa.table('rule_set_versions', sa.column('id', sa.Integer), sa.column('business_line', sa.String),
                    sa.column('version', sa.String), sa.column('content', sa.JSON), sa.column('reason', sa.Text),
                    sa.column('created_by', sa.Integer), sa.column('created_at', sa.DateTime))
    conn = op.get_bind()
    last = conn.execute(sa.select(sets).where(sets.c.business_line == "LED").order_by(sets.c.id.desc())).first()
    if last is None or any(p["name"] == "standard_cabinet_sizes" for p in last.content["params"]):
        return
    content = dict(last.content, params=[*params, *last.content["params"]])
    major, minor = map(int, re.fullmatch(r"v(\d+)\.(\d+)", last.version).groups())
    conn.execute(sets.insert().values(business_line="LED", version=f"v{major}.{minor + 1}", content=content, reason=REASON,
                                      created_by=None, created_at=utcnow()))


def downgrade() -> None:
    pass
