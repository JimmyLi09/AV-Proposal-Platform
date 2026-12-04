"""开发清单 R2 / R3：识别写法库（界面可改、带版本）和从确认中学。"""
from test_cr9_flow import new_project, start

from app.extract import fields as F


def test_extra_wordings_are_recognised_with_medium_confidence():
    F.EXTRA.clear()
    assert not any(f == "width_mm" for f, *_ in F.find_in_text("LED 屏体横向 4480", False))
    F.EXTRA.update({"width_mm": ["LED 屏体横向"], "height_mm": ["LED 屏体纵向"]})
    try:
        found = {f: (v, c) for f, v, c, _ in F.find_in_text("LED 屏体横向 4480 mm", False)}
        assert found["width_mm"] == (4480, "medium")
        assert F.label_field("LED 屏体纵向 (mm)") == "height_mm" and F.label_field("屏宽") == "width_mm"
    finally:
        F.EXTRA.clear()


def test_learn_from_a_manual_change_then_adopt_and_undo(tmp_path):
    from app.models import SourceFile

    c = start(tmp_path)
    p, base = new_project(c)
    # 一份读过的文件：原文里写「LED 屏体横向：4480」「LED 屏体纵向：2560」，内置写法认不出
    with c.app.state.Session() as db:
        db.add(SourceFile(project_id=p["id"], filename="drawing.pdf", file_type="pdf", stored_path="x/drawing.pdf",
                          sha256="0" * 64, size=1, uploaded_by=1, read_status="attached", grade="C",
                          read_text="Lobby LED\nLED 屏体横向：4480\nLED 屏体纵向：2560\n屏宽 4480"))
        db.commit()
    wordings = c.get("/api/recognition/LED").json()
    assert wordings["version"] == "v1.0" and wordings["content"] == {"labels": {}}
    assert {f["name"] for f in wordings["fields"]} >= {"width_mm", "height_mm", "pixel_pitch_mm"}

    v = c.get(base).json()
    c.put(f"{base}/inputs", json={"inputs": v["rev"]["inputs"] | {"width_mm": 4480, "height_mm": 2560}})
    items = [i for i in c.get("/api/kb/items").json() if i["kind"] == "label"]
    # 「屏宽 4480」内置写法认得，不建议；「LED 屏体横向」「LED 屏体纵向」建议加进识别写法库
    assert sorted((i["field"], i["words"]) for i in items) == [("height_mm", "LED 屏体纵向"), ("width_mm", "LED 屏体横向")]
    c.put(f"{base}/inputs", json={"inputs": v["rev"]["inputs"] | {"width_mm": 4480, "height_mm": 2560}})
    assert len([i for i in c.get("/api/kb/items").json() if i["kind"] == "label"]) == 2  # 不重复

    width = next(i for i in items if i["field"] == "width_mm")
    r = c.post(f"/api/kb/items/{width['id']}/adopt").json()
    assert r["result"] == {"target": "recognition", "version": "v1.1"}
    assert c.get("/api/recognition/LED").json()["content"] == {"labels": {"width_mm": ["LED 屏体横向"]}}
    c.post(f"/api/kb/items/{width['id']}/undo")
    latest = c.get("/api/recognition/LED").json()
    assert latest["version"] == "v1.2" and latest["content"] == {"labels": {}}


def test_wordings_are_edited_as_new_versions(tmp_path):
    c = start(tmp_path)
    w = c.get("/api/recognition/LED").json()
    body = {"base_id": w["id"], "content": {"labels": {"width_mm": ["Screen W", " LED 宽 "]}}, "reason": "试用"}
    v = c.post("/api/recognition/LED", json=body).json()
    assert v["version"] == "v1.1" and v["content"] == {"labels": {"width_mm": ["Screen W", "LED 宽"]}}
    assert c.post("/api/recognition/LED", json=body).status_code == 409  # base 过期
    bad = {"base_id": v["id"], "content": {"labels": {"width_mm": ["W1"]}}}
    assert c.post("/api/recognition/LED", json=bad).status_code == 422  # 写法里不能有数字
    bad = {"base_id": v["id"], "content": {"labels": {"cabinets": ["箱数"]}}}
    assert c.post("/api/recognition/LED", json=bad).status_code == 422  # 只能是读文件会认的字段
