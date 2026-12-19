"""CR-19：读图样本库。样本 + 正确答案；重跑三种读法逐字段算对错；和上一次比，变差的标出来；没认出来的文件一键加进来（复制一份）。"""
import pytest
from test_cr14_vision import SAMPLE, dover, upload
from test_cr9_flow import new_project, start

from app import settings as settings_api
from app import vision
from app.knowledge import samples


@pytest.fixture
def model(monkeypatch):
    """视觉模型可用；answer["width"] 改了就读出别的数（模拟换模型后变差）。"""
    answer = {"width": "3840"}
    monkeypatch.setattr(vision, "ready", lambda s: (True, "", ""))
    monkeypatch.setattr(vision, "chat", lambda s, b64: dover(width={"text": answer["width"], "confidence": 0.9,
                                                                    "source": "", "estimated": False}))
    return answer


def add(c, **answer):
    r = c.post("/api/samples", data={"line": "LED", "kind": "cad_screenshot", **answer},
               files={"file": ("dover.png", SAMPLE.read_bytes())})
    assert r.status_code == 201, r.text
    return r.json()


def test_rerun_scores_each_method_and_flags_what_got_worse(tmp_path, model):
    c = start(tmp_path)
    s = add(c, width_mm="3840", height_mm="2880")
    assert s["answer"] == {"width_mm": 3840, "height_mm": 2880}
    add(c)  # 没写答案的样本：照跑，不计分
    assert c.post("/api/samples/run?line=LED").status_code == 202
    data = c.get("/api/samples?line=LED").json()
    run = data["runs"][0]
    assert run["trigger"] == "manual" and run["model"] == "qwen2.5vl:7b" and run["worse"] == []
    assert run["summary"]["vision"]["width_mm"] == {"right": 1, "asked": 1, "wrong": []}
    assert run["summary"]["both"]["height_mm"]["right"] == 1
    assert run["summary"]["vision"]["pixel_pitch_mm"]["asked"] == 0
    assert run["results"][str(s["id"])]["vision"]["values"]["width_mm"] == 3840

    model["width"] = "3000"  # 换了模型，宽读错了
    c.post("/api/samples/run?line=LED")
    run = c.get("/api/samples?line=LED").json()["runs"][0]
    worse = {(w["mode"], w["field"]): w for w in run["worse"]}
    assert worse[("vision", "width_mm")] == {"mode": "vision", "field": "width_mm", "before": 1, "now": 0, "samples": [s["id"]]}
    assert ("vision", "height_mm") not in worse


def test_vision_off_still_runs_ocr(tmp_path):
    c = start(tmp_path)
    c.put("/api/settings/vision", json={"enabled": False})
    add(c, width_mm="3840")
    c.post("/api/samples/run?line=LED")
    run = c.get("/api/samples?line=LED").json()["runs"][0]
    s = next(iter(run["results"].values()))
    assert s["vision"] == {"values": {}, "skipped": "vision_off"} and s["both"] == s["ocr"] and run["model"] is None


def test_unread_file_is_copied_into_samples_and_answer_added_later(tmp_path, model):
    c = start(tmp_path)
    p, base = new_project(c)
    upload(c, p)
    f = c.get(base).json()["files"][0]
    s = c.post(f"/api/samples/from-file/{f['id']}?line=LED").json()
    assert s["source_file_id"] == f["id"] and s["answer"] == {} and s["kind"] == "cad_screenshot"
    assert c.post(f"/api/samples/from-file/{f['id']}?line=LED").json()["id"] == s["id"]  # 不重复加
    assert c.get(f"/api/samples/{s['id']}/file").content == SAMPLE.read_bytes()
    assert c.put(f"/api/samples/{s['id']}", json={"answer": {"width_mm": 3840}}).json()["answer"] == {"width_mm": 3840}
    c.delete(f"/api/samples/{s['id']}")
    assert c.get(f"/api/files/{f['id']}").content == SAMPLE.read_bytes()  # 原件不动
    assert c.get("/api/samples?line=LED").json()["items"] == []


def test_upgrades_trigger_a_rerun(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(settings_api, "run_in_background", lambda state, trigger: calls.append(trigger))
    monkeypatch.setattr(samples, "run_in_background", lambda state, trigger: calls.append(trigger))
    c = start(tmp_path)
    c.put("/api/settings/vision", json={"model": "qwen2.5vl:3b"})
    c.put("/api/settings/vision", json={"timeout_s": 300})  # 只改超时：不重跑
    w = c.get("/api/recognition/LED").json()
    r = c.post("/api/recognition/LED", json={"base_id": w["id"],
                                             "content": {"labels": {"width_mm": ["屏宽"]}}, "reason": "t"})
    assert r.status_code == 201, r.text
    assert calls == ["vision", "wordings"]


def test_bad_sample_is_refused(tmp_path):
    c = start(tmp_path)
    r = c.post("/api/samples", data={"line": "LED", "kind": "x"}, files={"file": ("a.png", SAMPLE.read_bytes())})
    assert r.status_code == 422
    r = c.post("/api/samples", data={"line": "LED"}, files={"file": ("a.exe", b"x")})
    assert r.status_code == 422


def test_new_release_reruns_once(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(samples, "run_in_background", lambda state, trigger: calls.append(trigger))
    c = start(tmp_path)
    state = c.app.state
    with state.Session() as db:
        samples.on_release(db, state)  # 源码运行没有版本号：不跑
        state.version = "0.11.0"
        samples.on_release(db, state)
        samples.on_release(db, state)  # 同一版本只跑一次
        state.version = "0.11.1"
        samples.on_release(db, state)
    assert calls == ["release", "release"]
