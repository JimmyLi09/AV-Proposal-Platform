"""CR-14：图片智能判读（本机视觉模型）。模型只读，数字解析、范围、置信度上限都在代码里；读到的都是候选值，要逐项确认。"""
from pathlib import Path

import pytest
from test_cr9_flow import new_project, start

from app import vision

SAMPLE = Path(__file__).parent / "fixtures" / "samples" / "cad_screenshot_dark.png"


def reading(text="", conf=0.0, source="", estimated=False):
    return {"text": text, "confidence": conf, "source": source, "estimated": estimated}


def dover(**over):
    """Dover 那张 CAD 截图，3000 的视觉模型实测读到的样子。"""
    raw = {"image_type": "drawing_screenshot", "image_type_confidence": 0.9, "environment": "indoor",
           "space": "方形模型底盘", "description": "方形模型底盘的长宽高尺寸及预留缝尺寸", "intent_guess": "site",
           "intent_reason": "图上标注了尺寸", "shape": "flat", "mount": "recessed", "mount_source": "看图判断：嵌在底盘里",
           "width": reading("3840", 0.9, "读自图上标注 3840"), "height": reading("2880", 0.9, "读自图上标注 2880"),
           "mount_height": reading("120", 0.6, "读自「3840*2880*120」"), "control_distance": reading(),
           "power_distance": reading(), "viewing_distance": reading(), "pitch": reading(),
           "other_text": ["模型底盘：3840*2880*120"]}
    return raw | over


@pytest.mark.parametrize("text,want,expected", [
    ("2400m m", "mm", 2400), ("2,400", "mm", 2400), ("2.4m", "mm", 2400), ("240cm", "mm", 2400),
    ("FFL+900", "mm", 900), ("约12米", "m", 12), ("APPROX. 12m", "m", 12), ("3500", "m", 3.5), ("", "mm", None),
])
def test_parse_length(text, want, expected):
    assert vision.parse_length(text, want) == expected


def test_parse_pitch():
    assert vision.parse_pitch("LED-01 P1.86") == 1.86 and vision.parse_pitch("2.5mm") == 2.5 and vision.parse_pitch("abc") is None


def test_only_local_addresses_are_allowed():
    assert vision.is_local_url("http://127.0.0.1:11434") and vision.is_local_url("http://192.168.1.241:11434")
    assert vision.is_local_url("http://localhost:11434")
    assert not vision.is_local_url("https://api.example.com") and not vision.is_local_url("http://8.8.8.8:11434")


def test_normalise_caps_confidence_and_keeps_one_number_in_one_field():
    out = vision.normalise(dover(control_distance=reading("2880", 0.8, "同一个数"),
                                 viewing_distance=reading("3m", 0.9, "按门高推算", estimated=True),
                                 pitch=reading("P99", 0.9)))
    got = {r["field"]: r for r in out["readings"]}
    assert got["width_mm"]["value"] == 3840 and got["height_mm"]["value"] == 2880
    assert got["width_mm"]["confidence"] == vision.C_GRADE_CAP  # C 级最多 75%
    assert got["nearest_viewing_m"]["confidence"] == vision.ESTIMATE_CAP  # 推算的最多 40%
    assert "signal_run_m" not in got  # 2880 已经当屏高用过
    assert {d["key"]: d["why"] for d in out["dropped"]} == {"control_distance": "reused", "pitch": "range"}
    assert out["info"] == [{"key": "mount_height", "value": 120, "confidence": 0.6, "raw": "120",
                            "source": "读自「3840*2880*120」", "estimated": False, "unit": "mm"}]
    assert out["kind"] == "drawing_screenshot" and out["kind_confidence"] == 0.75
    fields = {f["field"]: f for f in vision.fields_of(out)}
    assert {f["confidence"] for f in fields.values()} <= {"medium", "low"}  # 从不给 high：都要确认
    assert fields["installation"]["value"] == "embedded" and fields["environment"]["value"] == "indoor"


def test_garbage_from_the_model_is_safe():
    out = vision.normalise({"image_type": "poem", "width": {"text": "很宽"}, "other_text": "x"})
    assert out["kind"] is None and out["readings"] == [] and out["dropped"][0]["key"] == "width"


@pytest.fixture
def model_up(monkeypatch):
    calls = []
    monkeypatch.setattr(vision, "ready", lambda s: (True, "", ""))
    monkeypatch.setattr(vision, "chat", lambda s, b64: calls.append(s["model"]) or dover())
    return calls


def upload(c, p):
    r = c.post(f"/api/projects/{p['id']}/files", files={"files": ("dover.png", SAMPLE.read_bytes())})
    assert r.status_code == 201, r.text


def test_picture_is_judged_and_values_wait_for_confirmation(tmp_path, model_up):
    c = start(tmp_path)
    p, base = new_project(c)
    upload(c, p)
    view = c.get(base).json()
    f = view["files"][0]
    assert model_up == ["qwen2.5vl:7b"]
    assert f["grade"] == "B" and f["read_method"] == "视觉模型判读，OCR 对照"
    assert f["vision"]["engine"] == "vision" and f["vision"]["kind"] == "drawing_screenshot" and "detail" not in f["vision"]
    w = view["candidates"]["width_mm"][0]
    assert w["value"] == 3840 and w["confidence"] == "medium" and w["location"].startswith("视觉模型")
    assert "width_mm" not in (view["rev"]["inputs"] or {})  # 只是候选值：不会自己填进方案
    with_en = c.get(base, headers={"X-Lang": "en"}).json()["candidates"]["width_mm"][0]
    assert with_en["location"].startswith("Vision model")


def test_intent_controls_what_reaches_the_proposal(tmp_path, model_up):
    c = start(tmp_path)
    p, base = new_project(c)
    upload(c, p)
    fid = c.get(base).json()["files"][0]["id"]
    assert c.put(f"/api/files/{fid}/intent", json={"intent": "ref"}).json()["intent"] == "ref"
    cand = c.get(base).json()["candidates"]
    assert "width_mm" not in cand and "installation" in cand  # 参考效果：尺寸不用，形状 / 安装方式还可参考
    c.put(f"/api/files/{fid}/intent", json={"intent": "other"})
    assert c.get(base).json()["candidates"] == {}
    assert c.put(f"/api/files/{fid}/intent", json={"intent": "x"}).status_code == 422


def test_model_unavailable_falls_back_to_ocr(tmp_path, monkeypatch):
    monkeypatch.setattr(vision, "ready", lambda s: (False, "vision_down", "refused"))
    c = start(tmp_path)
    p, base = new_project(c)
    upload(c, p)
    f = c.get(base).json()["files"][0]
    assert f["vision"] == {"engine": "ocr", "fallback": "vision_down"}
    assert f["read_method"] == "先文字识别，再读尺寸"


def test_vision_settings_refuse_addresses_outside_the_company(tmp_path):
    c = start(tmp_path)
    assert c.get("/api/settings").json()["vision"]["model"] == "qwen2.5vl:7b"
    bad = c.put("/api/settings/vision", json={"url": "https://vision.example.com"})
    assert bad.status_code == 422
    ok = c.put("/api/settings/vision", json={"url": "http://192.168.1.241:11434/", "timeout_s": 300})
    assert ok.json()["url"] == "http://192.168.1.241:11434" and ok.json()["timeout_s"] == 300
    assert c.get("/api/settings").json()["vision"]["timeout_s"] == 300
    st = c.get("/api/settings/vision/status").json()
    assert st["local"] and st["service"] is False  # 测试机上没有 Ollama
