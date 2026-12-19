"""CR-16：历史案例库——导入公司统计表（D-1），筛选，02–04 / 05 列出最像的屏。"""
import io

import openpyxl
from test_cr9_flow import SAMPLE, new_project, start

from app.knowledge.cases import cabinet_of


def put(ws, row: int, cols: dict):
    for col, v in cols.items():
        ws.cell(row=row, column=col, value=v)


def workbook() -> bytes:
    wb = openpyxl.Workbook()
    done = wb.active
    done.title = "LED completed project"
    # 完成表列位：NO. 2, 名称 3, 客户 4, 地址 5, L 11, H 12, ㎡ 13, 模组 16, 型号 17, kW 18, 电源 19, 网线 20, 备注 22
    put(done, 4, {2: "#095", 3: "095-GMC", 4: "Perennials", 5: "Beside Skywaters", 11: 14080, 12: 4160, 13: 58.57,
                  16: 1144, 17: "P2.5 Straight Wall", 18: 26.36, 19: 23, 20: 27, 22: "320*160mm Modules 640*480mm Cabinet"})
    # 同一项目的第二块屏：不填项目名
    put(done, 5, {11: 4160, 12: 2400, 13: 9.98, 17: "P1.5", 19: 2, 20: 9})
    # 从进行中表整行搬过来的（A 列是年份，列位少一列）
    put(done, 6, {1: 2024, 2: "187-MSpaco LED", 3: "MCC", 4: "Tanah Merah", 10: 3840, 11: 2400, 12: 9.22,
                  15: 180, 16: "P1.5 640x480mm箱体屏", 17: 3.5, 18: 3, 19: "7 (1 Spare)"})
    going = wb.create_sheet("LED ongoing project")
    put(going, 4, {1: 2026, 2: "209-Woodlands LED", 3: "Sim Lian", 10: 5120, 11: 2880, 12: 14.75, 16: "P2.5", 18: 4, 19: 8})
    wb.create_sheet("Other")
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def test_cabinet_is_read_from_remarks():
    assert cabinet_of("320*160mm Modules 640*480mm Cabinet + 640*640mm Cabinet") == "640×480 + 640×640"
    assert cabinet_of("P1.5 640x480mm箱体屏") == "640×480" and cabinet_of(None) is None


def test_import_reads_both_layouts_and_continuation_rows(tmp_path):
    c = start(tmp_path)
    r = c.post("/api/cases/LED/import", files={"file": ("All the Project Links.xlsx", workbook())})
    assert r.status_code == 200, r.text
    assert r.json() == {"count": 4, "sheets": {"LED ongoing project": 1, "LED completed project": 3}}
    out = c.get("/api/cases/LED").json()
    assert out["total"] == 4 and out["imported"]["from"] == "All the Project Links.xlsx" and out["imported"]["by"] == "Jimmy"
    by = {(x["name"], x["width_mm"]): x for x in out["items"]}
    gmc = by[("095-GMC", 14080)]
    assert gmc["pitch"] == 2.5 and gmc["cabinet"] == "640×480" and gmc["power_cable"] == "23" and gmc["ref_no"] == "#095"
    second = by[("095-GMC", 4160)]  # 续行：沿用项目名、客户
    assert second["client"] == "Perennials" and second["pitch"] == 1.5
    moved = by[("187-MSpaco LED", 3840)]  # 进行中列位的行
    assert moved["client"] == "MCC" and moved["year"] == 2024 and moved["cabinet"] == "640×480"
    # 重新导入整份替换，不会重复
    c.post("/api/cases/LED/import", files={"file": ("again.xlsx", workbook())})
    assert c.get("/api/cases/LED").json()["total"] == 4


def test_filters_and_sorting(tmp_path):
    c = start(tmp_path)
    c.post("/api/cases/LED/import", files={"file": ("x.xlsx", workbook())})
    names = lambda **q: [x["name"] for x in c.get("/api/cases/LED", params=q).json()["items"]]  # noqa: E731
    assert names(pitch_min=1.4, pitch_max=1.6) == ["095-GMC", "187-MSpaco LED"]
    assert names(area_min=10) == ["095-GMC", "209-Woodlands LED"]
    assert names(q="woodlands") == ["209-Woodlands LED"]
    assert names(status="ongoing") == ["209-Woodlands LED"]
    assert names(sort="pitch", desc=False)[0] in ("095-GMC", "187-MSpaco LED")


def test_bad_uploads_are_refused(tmp_path):
    c = start(tmp_path)
    assert c.post("/api/cases/LED/import", files={"file": ("x.txt", b"hello")}).status_code == 422
    empty = io.BytesIO()
    openpyxl.Workbook().save(empty)
    r = c.post("/api/cases/LED/import", files={"file": ("x.xlsx", empty.getvalue())})
    assert r.status_code == 422 and "LED completed project" in r.json()["detail"]
    assert c.post("/api/cases/PJ/import", files={"file": ("x.xlsx", workbook())}).status_code == 422


def test_similar_cases_show_up_in_the_proposal(tmp_path):
    c = start(tmp_path)
    c.post("/api/cases/LED/import", files={"file": ("x.xlsx", workbook())})
    _, base = new_project(c)
    assert c.get(base).json()["similar_cases"] == []  # 还没有宽高
    v = c.put(f"{base}/inputs", json={"inputs": SAMPLE["input"] | {"width_mm": 3840, "height_mm": 2400,
                                                                     "pixel_pitch_mm": 1.5}}).json()
    top = v["similar_cases"]
    assert len(top) == 3 and top[0]["name"] == "187-MSpaco LED"  # 一样的尺寸、一样的点间距
