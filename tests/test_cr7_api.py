"""CR-7：投影方案和多面屏方案在页面接口上的行为（新建、录入、计算、客户版 BOQ、确认关、英文界面、升级）。"""
import copy
import io
import json
import re
from pathlib import Path

import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from docx import Document
from openpyxl import load_workbook
from pptx import Presentation

from app.db import MIGRATIONS, make_engine, migrate
from app.main import create_app
from app.rules.engine import load_seed

SAMPLES = Path(__file__).parent / "fixtures" / "samples"
CASES = json.loads((Path(__file__).parent / "fixtures" / "regression_cases.json").read_text(encoding="utf-8"))
CJK = re.compile(r"[　-〿一-鿿＀-￯]")
LED_RULES, LED_SAMPLE = load_seed("LED")
_, PJ_SAMPLE = load_seed("PJ")


def start(tmp_path, line):
    c = TestClient(create_app(tmp_path))
    c.__enter__()
    user = c.post("/api/users", json={"name": "Jimmy", "role": "PM"}).json()
    c.post("/api/session", json={"user_id": user["id"]})
    c.project = c.post("/api/projects", json={"name": "CR-7", "client": "Audax"}).json()["id"]
    c.proposal = c.post(f"/api/projects/{c.project}/proposals", json={"name": "Wall-1", "business_line": line}).json()["id"]
    return c


def put_inputs(c, inputs):
    r = c.put(f"/api/proposals/{c.proposal}/inputs", json={"inputs": inputs})
    assert r.status_code == 200, r.text
    return r.json()


def test_projection_proposal_end_to_end(tmp_path):
    c = start(tmp_path, "PJ")
    v = put_inputs(c, PJ_SAMPLE["input"])
    assert v["rev"]["status"] == "calculated" and v["rules_version"] == "v1.5" and v["shapes"][0] == "single"
    rows = {r["key"]: r for r in v["boq"]["rows"]}
    assert rows["projector"]["title"] == "Panasonic PT-BHZ611C laser projector" and rows["projector"]["qty"] == 5
    assert rows["lens"]["qty"] == 5 and rows["blender"]["qty"] == 1 and rows["transmission"]["qty"] == 5
    assert rows["cabling"]["specs"] == ["Video 5 + 1 spare (HDBaseT)", "Control CAT6 5 + 1 spare"]
    assert v["result"]["diagram"]["unmatched"] == [] and v["drawing"] is None
    xlsx = load_workbook(io.BytesIO(c.get(f"/api/proposals/{c.proposal}/boq.xlsx").content))
    assert any(row[1] == "Content production" for row in xlsx.active.iter_rows(values_only=True))
    en = c.get(f"/api/proposals/{c.proposal}", headers={"X-Lang": "en"}).json()
    leaks = [s for s in json.dumps(en["result"]["rules"], ensure_ascii=False).split('"') if CJK.search(s)]
    assert leaks == []
    for path in ("/api/rules/PJ", "/api/products/PJ", "/api/templates/PJ"):
        assert c.get(path).status_code == 200


def test_conflicting_file_values_wait_for_confirmation_on_a_projection_proposal(tmp_path):
    """Phoenix Sea「正文 4 台、图注 6 台」：同一个字段几份文件读到的不一样，进确认关，确认前不能计算。"""
    c = start(tmp_path, "PJ")
    files = [("files", (n, (SAMPLES / n).read_bytes())) for n in ("Lobby_Elevation_RevB.pdf", "Lobby_site_photo.jpg")]
    assert c.post(f"/api/projects/{c.project}/files", files=files).status_code == 201
    v = c.post(f"/api/proposals/{c.proposal}/fill-from-files").json()
    assert "wall_width_mm" in v["pending"] and v["rev"]["input_meta"]["wall_width_mm"]["conflict"]
    assert v["rev"]["status"] == "confirming" and v["result"] is None


def gmc_inputs():
    i = CASES["led_gmc_u_shape"]["input"]
    faces = [{k: f[k] for k in ("id", "name", "orientation", "width_mm", "height_mm")} for f in i["faces"]]
    return {k: x for k, x in LED_SAMPLE["input"].items() if k not in ("width_mm", "height_mm")} | {
        "shape": "U", "faces": faces, "corners": i["corners"]}


def test_multiface_led_proposal(tmp_path):
    c = start(tmp_path, "LED")
    # 2026-11-30 起箱体可用公司标准尺寸（320 宽）组合，B 面 8000 也拼得出；这里关掉组合，只用产品库登记的 640 宽
    rules = c.get("/api/rules/LED").json()
    content = rules["content"]
    next(p for p in content["params"] if p["name"] == "standard_cabinet_sizes")["value"] = ""
    assert c.post("/api/rules/LED", json={"content": content, "base_id": rules["id"], "reason": "只用产品库尺寸"}).status_code == 201
    c.proposal = c.post(f"/api/projects/{c.project}/proposals", json={"name": "Wall-2", "business_line": "LED"}).json()["id"]
    v = put_inputs(c, gmc_inputs())
    # 示例箱体 640 宽：B 面 8000 拼不出——开发清单 R6（2026-12-01）起系统先选最近的 7680（待确定），不再按面阻断
    assert v["rev"]["status"] == "calculated"
    assert v["result"]["auto"] == {"B.width_mm": {"from": 8000, "to": 7680, "options": [7680, 8320]}}
    assert [f["id"] for f in v["result"]["faces"]] == ["A", "B", "C"] and v["result"]["faces"][1]["width_mm"] == 7680
    assert v["result"]["multi"]["totals"]["circuits"] == 26
    boq = v["boq"]
    assert [r["group"] for r in boq["rows"]][:1] == ["A · Left"]
    assert {r["group"] for r in boq["rows"]} == {"A · Left", "B · Main", "C · Right", "共用"}
    # 同型号备品按整屏合计（S3）：不在每面重复，只在共用组出一行；共用组的线缆备用数按面加总
    shared = [r for r in boq["rows"] if r["group"] == "共用"]
    assert [r["key"] for r in shared] == ["processor", "server_pc", "power_cabling", "pooled:led_screen"]
    assert shared[-1]["title"] == "Spares: 78 modules, 5 power supply, 5 receiving card"
    assert shared[2]["specs"][:2] == ["DB box with 20 A single-phase MCB × 26 circuits",
                                      "3-core 2.5 mm² power cable × 29 (26 + 3 spare)"]
    assert shared[2]["specs"][3] == "CAT6 data cable × 29 (26 + 3 spare)"
    assert not any(s.startswith("Spares") for r in boq["rows"] if r["group"] != "共用" for s in r["specs"])
    # 视频处理器整屏 1 台（S5），只在共用组；每面不再各有一行处理器
    assert not any(r["key"].endswith(":processor") for r in boq["rows"])
    # 和单屏一样能改：按面的行改数量要写原因、标「手动」；手动添加的行放在共用组；导出照改过的出
    url = f"/api/proposals/{c.proposal}/boq"
    assert c.put(url, json={"rows": {"A:led_screen": {"qty": 24}}}).status_code == 422
    boq = c.put(url, json={"rows": {"A:led_screen": {"qty": 24, "reason": "按现场复尺"},
                                    "C:structure": {"specs": ["Hot-dip galvanised frame"]}},
                           "added": [{"title": "Cable trunking", "specs": [], "qty": 1, "unit": "lot"}]}).json()["boq"]
    rows = {r["key"]: r for r in boq["rows"]}
    assert rows["A:led_screen"]["qty"] == 24 and rows["A:led_screen"]["rule_qty"] == 23.96 and rows["A:led_screen"]["manual"]
    assert rows["C:structure"]["specs"] == ["Hot-dip galvanised frame"] and rows["C:led_screen"]["qty"] == 23.96
    assert boq["rows"][-1]["title"] == "Cable trunking" and boq["rows"][-1]["group"] == "共用"
    assert [m["key"] for m in boq["manual"]] == ["A:led_screen", "x1"]
    rows = list(load_workbook(io.BytesIO(c.get(f"{url}.xlsx").content)).active.iter_rows(values_only=True))
    assert (None, "B · Main", None, None) in rows and (len(boq["rows"]), "Cable trunking", 1, "lot") in rows
    assert (None, "- Hot-dip galvanised frame", None, None) in rows
    assert v["result"]["diagram"] is not None  # 三面都算出：有示意图
    en = c.get(f"/api/proposals/{c.proposal}", headers={"X-Lang": "en"}).json()["result"]
    leaks = [s for s in json.dumps([en["rules"], en["multi"]], ensure_ascii=False).split('"') if CJK.search(s)]
    assert leaks == []

    conflict = gmc_inputs()
    conflict["faces"][0] |= {"width_mm": None, "width_sources": [{"src": "平面图", "kind": "plan", "value": 5600},
                                                                 {"src": "LED 立面图", "kind": "elevation", "value": 5760}]}
    v = put_inputs(c, conflict)
    # D4：先按 LED 立面图 5760 算（待确定），不挡 05；提交审批前要人工复核选定
    assert v["result"]["multi"]["conflicts"][0]["picked"] == {"value": 5760, "src": "LED 立面图"}
    assert v["rev"]["status"] != "confirming" and v["flow"]["gates"]["02-04"] == ""
    assert any("需人工复核" in b for b in v["blockers"])


def test_upgrade_adds_the_s5_output_limit_as_a_new_rule_version(tmp_path):
    engine = make_engine(tmp_path / "avp.db")
    cfg = Config()
    cfg.set_main_option("script_location", str(MIGRATIONS))
    with engine.begin() as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "0009")
    old = copy.deepcopy(LED_RULES)
    old["params"] = [p for p in old["params"] if p["name"] != "output_max_px_w"]
    sets = sa.table("rule_set_versions", sa.column("business_line"), sa.column("version"),
                    sa.column("content", sa.JSON), sa.column("reason"), sa.column("created_at", sa.DateTime))
    with engine.begin() as conn:
        conn.execute(sets.insert().values(business_line="LED", version="v1.4", content=old, reason="试用",
                                          created_at=sa.func.now()))
    migrate(engine)
    with engine.connect() as conn:
        rows = conn.execute(sa.text("select version, content, reason from rule_set_versions order by id")).all()
    assert [r.version for r in rows][:2] == ["v1.4", "v1.5"] and "CR-7" in rows[1].reason  # 之后的迁移再加版本
    new = json.loads(rows[1].content)
    assert new["rules"] == old["rules"] and new["params"][-1]["name"] == "output_max_px_w"


def gmc_library(c):
    """示例产品库拼不出 GMC：箱体改成 320 宽（尺寸资料里没有，只为让 5760 / 8000 能拼），加 16 口控制器、4 路输出的处理器。"""
    lib = c.get("/api/products/LED").json()
    content = lib["content"]
    cab = next(p for p in content["products"] if p["id"] == "IC-25")
    cab["cabinet_sizes_mm"] = [[320, 640], [320, 480]]
    cab["cabinet_max"] = {"320x640": {"a": 0.48, "w": 100, "sample": True}, "320x480": {"a": 0.48, "w": 60, "sample": True}}
    common = {"brand": "Sample", "status": "approved", "scenes": ["indoor"], "sample": True, "datasheet": ""}
    content["products"] += [common | {"id": "SC-16", "category": "controller", "model": "SC-16", "capacity_px": 10_400_000, "ports": 16},
                            common | {"id": "SP-8", "category": "processor", "model": "SP-8", "inputs": 4, "max_px": 13_500_000,
                                      "outputs": 4}]
    assert c.post("/api/products/LED", json={"base_id": lib["id"], "reason": "GMC", "content": content}).status_code == 201
    assert c.post(f"/api/proposals/{c.proposal}/upgrade", json={"parts": ["library"]}).status_code == 200


def test_multiface_led_diagram_in_the_proposal(tmp_path):
    c = start(tmp_path, "LED")
    gmc_library(c)
    v = put_inputs(c, gmc_inputs())
    assert v["rev"]["status"] == "calculated"
    d = v["result"]["diagram"]
    assert d["unmatched"] == [] and [r["id"] for r in d["faces"]] == ["A", "B", "C"]
    assert d["nodes"]["processor"]["model"] == "SP-8" and d["nodes"]["B:controller"]["model"] == "SC-16"
    doc = Document(io.BytesIO(c.get(f"/api/proposals/{c.proposal}/proposal.docx").content))
    assert "系统图（Level 1）" in [p.text for p in doc.paragraphs if p.style.name.startswith("Heading")]
    texts = [cell.text for t in doc.tables for row in t.rows for cell in row.cells]
    assert "控制器 B" in texts and "配电箱 C" in texts and "LED 屏 A · Left" in texts
    prs = Presentation(io.BytesIO(c.get(f"/api/proposals/{c.proposal}/proposal.pptx").content))
    assert any(sh.has_text_frame and sh.text_frame.text == "System diagram" for s in prs.slides for sh in s.shapes)
    en = c.get(f"/api/proposals/{c.proposal}", headers={"X-Lang": "en"}).json()["result"]["diagram"]
    assert not CJK.search(en["svg"].replace("Wall-1", "")) and en["nodes"]["A:db_box"]["title"] == "DB box A"


def test_multiface_led_unfolded_drawing(tmp_path):
    """多面屏一张展开总图（2026-11-09 Jimmy 选定）：每面按自己的 W1 接线，回路、网线编号整屏连续，箱体编号前加面；
    手动换回路只能换到同一面的编号里；SVG / DXF / PDF / 箱体清单 Excel 都能导出。"""
    import ezdxf
    c = start(tmp_path, "LED")
    gmc_library(c)
    v = put_inputs(c, gmc_inputs())
    d = v["drawing"]
    assert [p["label"] for p in d["panels"]] == ["A · Left", "B · Main", "C · Right"]
    a, b, cc = d["panels"]
    assert (a["x"], b["x"], cc["x"]) == (0, 5760 + 2000, 5760 + 2000 + 8000 + 2000) and d["width"] == 23520
    assert b["circuits"][0] == a["circuits"][1] + 1 and cc["cables"][0] == b["cables"][1] + 1
    assert len(d["circuits"]) == v["result"]["multi"]["totals"]["circuits"] and d["canvas_px"] == [7808, 1664]
    assert sum(s["count"] for s in d["sizes"].values()) == len(d["cabinets"]) == v["result"]["multi"]["totals"]["cabinets"]
    first_b = next(x for x in d["cabinets"] if x["id"] == "B-R1C1")
    assert first_b["face"] == "B" and b["circuits"][0] <= first_b["circuit"] <= b["circuits"][1]
    assert [x["item"] for x in d["basis"]][:2] == ["A · 箱体排布", "A · 分辨率"]

    url = f"/api/proposals/{c.proposal}"
    r = c.put(f"{url}/drawing", json={"power": {"B-R1C1": a["circuits"][0]}})  # A 面的回路：不行
    assert r.status_code == 422 and f"{b['circuits'][0]}–{b['circuits'][1]}" in r.json()["detail"]
    target = first_b["circuit"] + 1
    d2 = c.put(f"{url}/drawing", json={"power": {"B-R1C1": target}}).json()["drawing"]
    assert d2["edits"]["power"] == {"B-R1C1": target} and d2["manual"] == {"power": 1, "data": 0}
    assert next(x for x in d2["cabinets"] if x["id"] == "B-R1C1")["circuit"] == target

    svg = c.get(f"{url}/drawing.svg").text
    assert 'class="drawing wide"' in svg and "A · Left · 5760 × 4160" in svg and 'data-cab="C-R1C1"' in svg
    assert "5760 × 4160 + 8000 × 4160 + 5760 × 4160 mm" in svg and "7808 × 1664" in svg
    doc = ezdxf.read(io.StringIO(c.get(f"{url}/drawing.dxf").content.decode("utf-8")))
    texts = [e.dxf.text for e in doc.modelspace().query("TEXT")]
    assert {"A · Left 5760x4160", "B · Main 8000x4160", "C · Right 5760x4160", "B-R1C1"} <= set(texts)
    dims = len(doc.modelspace().query("DIMENSION"))
    assert dims == sum(p["cols"] + 1 + len(p["rows"]) + 1 for p in d["panels"])
    rows = list(load_workbook(io.BytesIO(c.get(f"{url}/cabinets.xlsx").content)).active.iter_rows(values_only=True))
    assert rows[4][0] == "A-R1C1" and rows[-1][0].startswith("C-")
    assert c.get(f"{url}/drawing.pdf").content[:4] == b"%PDF"
    doc = Document(io.BytesIO(c.get(f"{url}/proposal.docx").content))
    assert "拼接与线路图" in [p.text for p in doc.paragraphs if p.style.name.startswith("Heading")]


def test_hidden_overall_size_does_not_block_a_multiface_led(tmp_path):
    """2026-11-20 Phoenix Electric Showroom：选了弧形（多面屏）后，确认表不列整屏宽 / 高，
    但文件里读到的屏宽 / 屏高（中置信度）一直算「还有 2 个字段没确认」，下一步过不去。"""
    c = start(tmp_path, "LED")
    files = [("files", ("Dimension_lines.png", (SAMPLES / "Dimension_lines.png").read_bytes()))]
    assert c.post(f"/api/projects/{c.project}/files", files=files).status_code == 201
    v = c.post(f"/api/proposals/{c.proposal}/fill-from-files").json()
    hidden = {"width_mm", "height_mm"} & set(v["pending"])
    assert hidden, v["pending"]  # 平面单屏：照常要确认
    for name in set(v["pending"]) - hidden:  # 确认表里看得到的照常确认
        v = c.post(f"/api/proposals/{c.proposal}/confirm", json={"field": name}).json()
    assert set(v["pending"]) == hidden
    inputs = {k: x for k, x in LED_SAMPLE["input"].items() if k not in ("width_mm", "height_mm")} | v["rev"]["inputs"]
    inputs |= {"shape": "curved", "faces": [{"id": "A", "name": "Curve", "orientation": "wall", "width_mm": 8320, "height_mm": 2560}]}
    v = c.put(f"/api/proposals/{c.proposal}/inputs", json={"inputs": inputs}).json()
    assert v["pending"] == []
    assert "没确认" not in v["flow"]["gates"]["02-04"], v["flow"]["gates"]["02-04"]
