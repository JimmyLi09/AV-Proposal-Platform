"""CR-18：辅材 / 线材库——产品库加 4 类，BOQ 写出型号；没入库时 BOQ 照旧、待补看板列出来（不阻断）。"""
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from test_cr15_one_page import at_05
from test_cr9_flow import start

from app.db import MIGRATIONS, make_engine
from app.templates import accessories


def spec(v, key, word):
    row = next(r for r in v["boq"]["rows"] if r["key"].endswith(key))
    return next((s for s in [row["title"], *row["specs"]] if word in s), None)


def add_products(c, *items):
    lib = c.get("/api/products/LED").json()
    content = lib["content"] | {"products": lib["content"]["products"] + list(items)}
    r = c.post("/api/products/LED", json={"content": content, "reason": "CR-18 辅材", "base_id": lib["id"]})
    assert r.status_code in (200, 201), r.text


ACC = {"status": "approved", "datasheet": "", "sample": False, "spec": "", "unit": ""}


def test_accessories_name_their_model_in_the_boq(tmp_path):
    c = start(tmp_path)
    base, v = at_05(c)
    assert spec(v, "power_cabling", "power cable").startswith("3-core 2.5 mm² power cable ×")  # 没入库：照旧
    gaps = c.get("/api/products/LED").json()["gaps"]
    missing = {g["id"] for g in gaps if g.get("missing")}
    assert {"+cable:power", "+cable:data", "+power_dist:", "+media:pc", "+mount:steel"} <= missing
    add_products(c,
                 ACC | {"id": "PC-25", "category": "cable", "brand": "Keystone", "model": "RVV 3×2.5", "kind": "power",
                        "size_mm2": 2.5, "ampacity_a": 20, "max_length_m": None},
                 ACC | {"id": "PC-40", "category": "cable", "brand": "Keystone", "model": "RVV 3×4", "kind": "power",
                        "size_mm2": 4, "ampacity_a": 27, "max_length_m": None},
                 ACC | {"id": "DB-20", "category": "power_dist", "brand": "Schneider", "model": "DB4 20A", "mcb_a": 20,
                        "ways": 4, "phase": "1"},
                 ACC | {"id": "MPC", "category": "media", "brand": "Dell", "model": "OptiPlex 7010", "kind": "pc",
                        "outputs": 2, "output_type": "HDMI"})
    v = c.post(f"{base}/upgrade", json={"parts": ["library"]}).json()
    assert spec(v, "power_cabling", "power cable").startswith("3-core 2.5 mm² power cable · Keystone RVV 3×2.5 ×")  # 线径对得上的
    assert spec(v, "power_cabling", "DB box").startswith("DB box · Schneider DB4 20A with")
    assert "Dell OptiPlex 7010" in spec(v, "server_pc", "Server PC")
    assert spec(v, "power_cabling", "CAT6").startswith("CAT6 data cable ×")  # 网线还没入库：照旧
    missing = {g["id"] for g in c.get("/api/products/LED").json()["gaps"] if g.get("missing")}
    assert missing == {"+cable:data", "+mount:steel"}


def test_bad_kind_is_refused(tmp_path):
    c = start(tmp_path)
    lib = c.get("/api/products/LED").json()
    bad = ACC | {"id": "X", "category": "cable", "brand": "", "model": "X", "kind": "rope"}
    r = c.post("/api/products/LED", json={"content": lib["content"] | {"products": lib["content"]["products"] + [bad]},
                                           "reason": "x", "base_id": lib["id"]})
    assert r.status_code == 422


def test_migration_adds_a_template_version_with_model_slots(tmp_path):
    """服务器上已有的模板：迁移另存一个新版本，旧版本不变；改过的写法不动。"""
    old = accessories.REPLACE
    content = {"boq": {"group": "x", "rows": [{"key": "a", "title": "t", "specs": [o for o, _ in old], "qty": 1, "unit": "lot"}]}}
    new = accessories.apply(content)
    assert all(n in new["boq"]["rows"][0]["specs"] for _, n in old)
    assert accessories.apply(new) is None
    engine = make_engine(tmp_path / "m.db")
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0025")
        conn.execute(sa.text("INSERT INTO template_versions (business_line, version, content, reason, created_at) "
                             "VALUES ('LED', 'v1.0', :c, 'seed', '2026-01-01')"), {"c": __import__("json").dumps(content)})
        command.upgrade(cfg, "0026")
        rows = conn.execute(sa.text("SELECT version, reason FROM template_versions ORDER BY id")).all()
    assert [r[0] for r in rows] == ["v1.0", "v1.1"] and "CR-18" in rows[1][1]
