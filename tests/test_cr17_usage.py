"""CR-17：01「主要播放什么、电脑谁提供」——BOQ 的播控电脑行、示意图的信号源框跟着变；存在 Rev 的输入里。"""
from test_cr15_one_page import at_05
from test_cr9_flow import new_project, start


def server_pc(v):
    return next((r for r in v["boq"]["rows"] if r["key"].endswith("server_pc")), None)


def test_usage_answers_drive_boq_and_diagram(tmp_path):
    c = start(tmp_path)
    base, v = at_05(c)
    assert server_pc(v)["note"] == "Client may provide"  # 没回答：照模板
    assert v["result"]["diagram"]["nodes"]["source"]["model"] == "播放器或电脑"

    v = c.put(f"{base}/usage", json={"usage_play": "meeting", "usage_pc": "us"}).json()
    assert server_pc(v)["note"] == "" and server_pc(v)["qty"] == 1
    assert v["result"]["diagram"]["nodes"]["source"]["model"] == "电脑（HDMI）"
    assert v["rev"]["inputs"]["usage_play"] == "meeting"
    assert v["flow"]["pull"]["changed"] == []  # 05 已带入的也一起改，不会提示重新带入
    assert v["pending"] == []  # 用途不用确认

    v = c.put(f"{base}/usage", json={"usage_play": "ads", "usage_pc": "client"}).json()
    assert server_pc(v) is None  # 客户自备：不进 BOQ
    assert [r["no"] for r in v["boq"]["rows"]] == list(range(1, len(v["boq"]["rows"]) + 1))
    en = c.get(base, headers={"X-Lang": "en"}).json()
    assert en["result"]["diagram"]["nodes"]["source"]["model"] == "Media player"


def test_usage_can_be_answered_before_any_file(tmp_path):
    c = start(tmp_path)
    _, base = new_project(c)
    v = c.put(f"{base}/usage", json={"usage_play": "live"}).json()
    assert v["rev"]["inputs"] == {"usage_play": "live"} and v["flow"]["reached"] == 1
    assert c.put(f"{base}/usage", json={"usage_play": "karaoke"}).status_code == 422
