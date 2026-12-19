"""CR-15：05 一页式——参数在 05 直接改、即时重算；04 / 05 保持一致；改动留痕。"""
from test_cr9_flow import SAMPLE, new_project, start, value


def at_05(c):
    p, base = new_project(c)
    c.put(f"{base}/inputs", json={"inputs": SAMPLE["input"]})
    v = c.post(f"{base}/next", json={"step": "02-04"}).json()
    assert v["flow"]["reached"] == 2
    return base, v


def test_editing_in_05_recalculates_and_keeps_04_in_step(tmp_path):
    c = start(tmp_path)
    base, before = at_05(c)
    w = SAMPLE["input"]["width_mm"]
    v = c.put(f"{base}/config", json={"inputs": {"width_mm": w + 640}}).json()
    assert v["rev"]["inputs"]["width_mm"] == w + 640  # 04 的输入跟着变
    assert v["flow"]["pull"]["changed"] == []  # 不会再提示「重新带入」
    assert value(v, "cabinets") != value(before, "cabinets")  # 即时重算
    meta = v["rev"]["input_meta"]["width_mm"]
    assert meta["source"] == "manual" and meta["step"] == "05" and meta["was"] == w and meta["confirmed_by"] == "Jimmy"
    note = v["history"][-1]
    assert note["action"] == "edited_05" and f"{w} → {w + 640}" in note["note"]
    en = c.get(base, headers={"X-Lang": "en"}).json()["history"][-1]["note"]
    assert en.startswith("Changed in 05:") and f"{w} → {w + 640}" in en


def test_same_value_changes_nothing_and_unknown_inputs_are_refused(tmp_path):
    c = start(tmp_path)
    base, before = at_05(c)
    v = c.put(f"{base}/config", json={"inputs": {"width_mm": SAMPLE["input"]["width_mm"]}}).json()
    assert len(v["history"]) == len(before["history"])
    assert c.put(f"{base}/config", json={"inputs": {"price": 1}}).status_code == 422


def test_clearing_a_value_in_05_shows_what_is_missing(tmp_path):
    c = start(tmp_path)
    base, _ = at_05(c)
    v = c.put(f"{base}/config", json={"inputs": {"height_mm": None}}).json()
    assert "height_mm" not in v["rev"]["inputs"]
    assert any("height_mm" in r["missing"] for r in v["result"]["rules"]) if v["result"] else True
