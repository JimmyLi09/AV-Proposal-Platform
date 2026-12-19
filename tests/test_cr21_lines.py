"""CR-21：业务线注册表。流程按注册的属性走，不写死 LED / 投影。"""
import re
from pathlib import Path

import pytest
from test_cr9_flow import new_project, start

from app import lines
from app.i18n import use

WEB = Path(__file__).parent.parent / "web" / "src"


def test_led_and_projection_are_registered():
    assert lines.codes() == ["LED", "PJ"]
    led, pj = lines.get("LED"), lines.get("PJ")
    assert led.family == "screen" and led.dims == ("width_mm", "height_mm")
    assert pj.family == "projection" and pj.dims == ("wall_width_mm", "wall_height_mm")
    assert led.has(lines.LOAD_BUDGET) and not pj.has(lines.LOAD_BUDGET)
    assert pj.has(lines.COMPLETENESS) and not led.has(lines.COMPLETENESS)
    with use("en"):
        assert pj.label() == "Projection" and led.label(multi=True) == "Multi-face LED"
    assert pj.label(multi=True) == "多面投影"


def test_lines_api_lists_registry_in_ui_language(tmp_path):
    c = start(tmp_path)
    out = c.get("/api/lines").json()
    assert [x["code"] for x in out] == ["LED", "PJ"]
    assert out[1]["name"] == "投影" and "completeness" in out[1]["features"]
    assert c.get("/api/lines", headers={"X-Lang": "en"}).json()[1]["name"] == "Projection"


def test_proposal_carries_line_info_and_unknown_line_is_refused(tmp_path):
    c = start(tmp_path)
    p, base = new_project(c)
    view = c.get(base).json()
    assert view["proposal"]["line"]["family"] == "screen"
    r = c.post(f"/api/projects/{p['id']}/proposals", json={"business_line": "XX"})
    assert r.status_code == 422


def test_a_new_line_needs_no_flow_code(tmp_path):
    """加一条业务线只要注册：业务线列表、接口校验、名称都跟着变（规则包等内容另按 6 样准备）。"""
    lines.register(lines.Line(code="TV", name=("电视拼接墙", "Video wall"), multi_name=("多面拼接墙", "Multi-face video wall"),
                              family="screen", noun=("拼接墙", "video wall"), dims=("width_mm", "height_mm")))
    try:
        c = start(tmp_path)
        assert [x["code"] for x in c.get("/api/lines").json()] == ["LED", "PJ", "TV"]
        assert lines.valid("TV") and lines.get("TV").label(multi=True) == "多面拼接墙"
        assert c.get("/api/unread?line=TV").json()["items"] == []
    finally:
        lines.unregister("TV")
    assert not lines.valid("TV")


@pytest.mark.parametrize("path", sorted(WEB.glob("*.tsx")) + sorted(WEB.glob("*.ts")), ids=lambda p: p.name)
def test_frontend_has_no_hardcoded_line_codes(path):
    """界面的业务线列表从 /api/lines 读：组件里不再出现 "LED" / "PJ" 字面量判断。"""
    code = re.sub(r"//.*|/\*.*?\*/", "", path.read_text(encoding="utf-8"), flags=re.S)
    assert not re.search(r"""["'](?:LED|PJ)["']""", code), path.name
