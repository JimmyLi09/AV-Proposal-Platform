"""CR-16：历史案例库——公司《All the Project Links》统计表（D-1）的 LED 工作表，每行一块屏。

读表的做法移植自 Project Platform（3000）services/drawing/avdrawing/cases.py（2026-09-28），按行识别列位：
- 完成表里有一批行是从进行中表整行搬过来的（A 列是年份），按尺寸和面积对得上哪种列位来判断；
- 同一项目的第二、三块屏写在下一行、不再填项目名，并入上一个项目；
- 不读 MAIN CON 列（那里是联系人电话）。
重新导入整份替换表里来的案例；方案批准后自动加的案例（CR-20）不动。
案例只作参考：02–04 / 05 列出最像的几个，「套用」只是把建议值填进去，数量照旧由规则算。
"""
import io
import re

import openpyxl
from fastapi import APIRouter, Depends, HTTPException, UploadFile
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from .. import lines
from ..api import get_db, iso, require_user
from ..i18n import tr
from ..models import CaseRecord, Project, User, utcnow

router = APIRouter(prefix="/cases")

LAYOUTS = {
    "ongoing": {"year": 1, "name": 2, "client": 3, "address": 4, "L": 10, "H": 11, "sqm": 12,
                "modules": 15, "type": 16, "kw": 17, "power_cable": 18, "data_cable": 19, "remarks": 21},
    "completed": {"ref_no": 2, "name": 3, "client": 4, "address": 5, "L": 11, "H": 12, "sqm": 13,
                  "modules": 16, "type": 17, "kw": 18, "power_cable": 19, "data_cable": 20, "remarks": 22},
}
# 统计表里每条业务线的工作表（以后加业务线时在这里加它的工作表，CR-21）
SHEETS = {"LED": {"LED ongoing project": "ongoing", "LED completed project": "completed"}}
FIRST_ROW = 4
PROJECT = ("ref_no", "year", "name", "client", "address")
SCREEN = ("L", "H", "sqm", "type")
MAX_BYTES = 30 * 1024 * 1024


def num(v) -> float | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v)
    if isinstance(v, str):
        m = re.search(r"-?\d+(?:\.\d+)?", v.replace(",", ""))
        if m:
            return float(m.group())
    return None


def text(v) -> str | None:
    if v is None:
        return None
    s = re.sub(r"\s+", " ", str(v)).strip()
    return s or None


def pitch_of(type_text) -> float | None:
    m = re.search(r"P\s*([0-9]+(?:\.[0-9]+)?)", str(type_text or ""), re.I)
    return float(m.group(1)) if m else None


def cabinet_of(*texts) -> str | None:
    """备注 / 型号里写的箱体尺寸（「640*480mm Cabinet」「640x640」）→ 「640×480」，几种用 + 连起来。"""
    found = []
    for t in texts:
        for a, b in re.findall(r"(\d{3,4})\s*[x×*]\s*(\d{3,4})\s*(?:mm)?\s*(?:cabinet|箱体)", str(t or ""), re.I):
            if f"{a}×{b}" not in found:
                found.append(f"{a}×{b}")
    return " + ".join(found) or None


def _year(v) -> int | None:
    y = num(v) if not hasattr(v, "year") else None
    return int(y) if y and 1990 < y < 2100 else None


def _cell(row, layout: str, key: str):
    i = LAYOUTS[layout].get(key)
    return row[i - 1] if i and i - 1 < len(row) else None


def _fits(row, layout: str) -> bool:
    L, H, S = (num(_cell(row, layout, k)) for k in ("L", "H", "sqm"))
    return bool(L and H and S) and abs(L * H / 1e6 - S) <= 0.05 * S + 0.01


def _layout(row, status: str, prev: str) -> str:
    if _year(_cell(row, "ongoing", "year")):
        return "ongoing"
    for layout in (status, *(k for k in LAYOUTS if k != status)):
        if _fits(row, layout):
            return layout
    return status if text(_cell(row, status, "name")) else prev


def read(data: bytes, line: str) -> tuple[list[dict], dict]:
    wb = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    cases, sheets = [], {}
    for sheet, status in SHEETS.get(line, {}).items():
        if sheet not in wb.sheetnames:
            sheets[sheet] = None
            continue
        n, head, layout = 0, None, status
        for row in wb[sheet].iter_rows(min_row=FIRST_ROW, values_only=True):
            layout = _layout(row, status, layout)

            def get(k, row=row, layout=layout):
                return _cell(row, layout, k)
            if not text(get("name")) and not (head and any(get(k) is not None for k in SCREEN)):
                continue
            modules = num(get("modules"))
            case = {"sheet": sheet, "status": status, "ref_no": text(get("ref_no")), "year": _year(get("year")),
                    "name": text(get("name")), "client": text(get("client")), "address": text(get("address")),
                    "width_mm": num(get("L")), "height_mm": num(get("H")), "sqm": num(get("sqm")),
                    "pitch": pitch_of(get("type")), "modules": int(modules) if modules else None, "kw": num(get("kw")),
                    "power_cable": text(get("power_cable")), "data_cable": text(get("data_cable")),
                    "product": text(get("type")), "remarks": text(get("remarks"))}
            case["cabinet"] = cabinet_of(case["remarks"], case["product"])
            if case["name"]:
                head = case
            else:
                for k in PROJECT:
                    case[k] = case[k] or head[k]
            cases.append(case)
            n += 1
        sheets[sheet] = n
    return cases, sheets


def case_out(c: CaseRecord) -> dict:
    return {"id": c.id, "line": c.business_line, "source": c.source, "status": c.status, "ref_no": c.ref_no, "year": c.year,
            "name": c.name, "client": c.client, "address": c.address, "width_mm": c.width_mm, "height_mm": c.height_mm,
            "sqm": c.sqm, "pitch": c.pitch, "cabinet": c.cabinet, "modules": c.modules, "kw": c.kw,
            "power_cable": c.power_cable, "data_cable": c.data_cable, "product": c.product, "remarks": c.remarks,
            "proposal_id": c.proposal_id}


@router.post("/{line}/import")
async def import_sheet(line: str, file: UploadFile, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """导入统计表：整份替换表里来的案例（方案批准后自动加的不动）。"""
    if not lines.valid(line) or line not in SHEETS:
        raise HTTPException(422, tr("这条业务线还没有统计表的工作表设置", "No case sheets are set up for this business line"))
    data = await file.read()
    if len(data) > MAX_BYTES or not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
        raise HTTPException(422, tr("请上传统计表 Excel（.xlsx）", "Upload the project statistics Excel (.xlsx)"))
    try:
        cases, sheets = read(data, line)
    except Exception as e:  # 文件坏了、不是 Excel
        raise HTTPException(422, tr(f"读不了这份 Excel：{type(e).__name__}", f"Cannot read this Excel: {type(e).__name__}")) from e
    if not cases:
        raise HTTPException(422, tr("没找到 LED 工作表或表里没有项目行：工作表名要是 " + "、".join(SHEETS[line]),
                                    "No case rows found: the sheets must be named " + ", ".join(SHEETS[line])))
    db.execute(delete(CaseRecord).where(CaseRecord.business_line == line, CaseRecord.source == "sheet"))
    for c in cases:
        db.add(CaseRecord(business_line=line, source="sheet", imported_by=user.id, imported_from=file.filename, **c))
    db.commit()
    return {"count": len(cases), "sheets": sheets}


@router.get("/{line}")
def list_cases(line: str, q: str = "", status: str = "", pitch_min: float | None = None, pitch_max: float | None = None,
               area_min: float | None = None, area_max: float | None = None, sort: str = "sqm", desc: bool = True,
               db: Session = Depends(get_db)):
    rows = db.scalars(select(CaseRecord).where(CaseRecord.business_line == line)).all()
    words = [w.casefold() for w in q.split() if w]

    def keep(c: CaseRecord) -> bool:
        hay = " ".join(str(x or "") for x in (c.name, c.client, c.address, c.product, c.remarks, c.ref_no)).casefold()
        return (all(w in hay for w in words) and (not status or c.status == status)
                and (pitch_min is None or (c.pitch is not None and c.pitch >= pitch_min))
                and (pitch_max is None or (c.pitch is not None and c.pitch <= pitch_max))
                and (area_min is None or (c.sqm is not None and c.sqm >= area_min))
                and (area_max is None or (c.sqm is not None and c.sqm <= area_max)))
    key = sort if sort in ("sqm", "pitch", "year", "name", "client", "kw") else "sqm"
    have = [c for c in rows if keep(c) and getattr(c, key) is not None]
    rest = [c for c in rows if keep(c) and getattr(c, key) is None]
    have.sort(key=lambda c: getattr(c, key), reverse=desc)
    last = db.scalars(select(CaseRecord).where(CaseRecord.business_line == line, CaseRecord.source == "sheet")
                      .order_by(CaseRecord.id.desc())).first()
    return {"total": len(rows), "items": [case_out(c) for c in have + rest],
            "imported": {"from": last.imported_from, "by": last.importer.name if last.importer else None,
                         "at": iso(last.imported_at)} if last else None}


def similar_cases(db: Session, line: str, inputs: dict, limit: int = 3) -> list[dict]:
    """最像的几个案例：面积越接近越像，点间距一样加分，长宽比接近加分。没有宽高时不找。"""
    w_key, h_key = lines.get(line).dims
    w, h = inputs.get(w_key), inputs.get(h_key)
    if not (isinstance(w, (int, float)) and isinstance(h, (int, float)) and w > 0 and h > 0):
        return []
    area, ratio, pitch = w * h / 1e6, w / h, inputs.get("pixel_pitch_mm")
    scored = []
    for c in db.scalars(select(CaseRecord).where(CaseRecord.business_line == line)):
        if not (c.width_mm and c.height_mm):
            continue
        a = c.width_mm * c.height_mm / 1e6
        score = 3 * min(a, area) / max(a, area)
        r = c.width_mm / c.height_mm
        score += min(r, ratio) / max(r, ratio)
        if pitch and c.pitch and abs(c.pitch - pitch) < 0.01:
            score += 2
        scored.append((score, c))
    scored.sort(key=lambda x: -x[0])
    out, seen = [], set()
    for score, c in scored:
        k = (c.name, c.width_mm, c.height_mm)
        if k in seen:  # 统计表里同一块屏有时重复两行
            continue
        seen.add(k)
        out.append(case_out(c) | {"score": round(score, 2)})
        if len(out) == limit:
            break
    return out


def add_approved(db: Session, prop, result: dict | None, rev) -> None:
    """CR-20：方案批准后自动加进历史案例（来源 = 平台），以后的项目就能对照它。同一方案重新批准替换旧的一条。"""
    if not result or not lines.valid(prop.business_line):
        return
    w_key, h_key = lines.get(prop.business_line).dims
    inputs = rev.inputs or {}
    values = result.get("values") or {}
    db.execute(delete(CaseRecord).where(CaseRecord.proposal_id == prop.id))
    w, h = inputs.get(w_key), inputs.get(h_key)
    project = db.get(Project, prop.project_id)
    db.add(CaseRecord(business_line=prop.business_line, source="platform", proposal_id=prop.id, status="approved",
                      name=project.name, client=project.client, address=project.location,
                      width_mm=w, height_mm=h, sqm=round(w * h / 1e6, 2) if w and h else None,
                      pitch=inputs.get("pixel_pitch_mm"), modules=values.get("modules"),
                      kw=values.get("power_kw"), power_cable=str(values.get("power_cables") or "") or None,
                      data_cable=str(values.get("data_cables") or "") or None, year=utcnow().year,
                      remarks=f"v{rev.rev_no}", imported_at=utcnow()))


def sync_kb_project(db: Session, key: str, record: dict | None, project_no: str | None = None) -> None:
    """CR-20：资料库「以往项目」的记录采用（或撤销）后，同步成一条历史案例（来源 = 资料库）；记录没了就删掉那条。"""
    db.execute(delete(CaseRecord).where(CaseRecord.source == "kb", CaseRecord.imported_from == key))
    if not record or not lines.valid(record.get("line", "")):
        return
    w_key, h_key = lines.get(record["line"]).dims
    inputs, actual = record.get("inputs") or {}, record.get("actual") or {}
    w, h = inputs.get(w_key), inputs.get(h_key)
    db.add(CaseRecord(business_line=record["line"], source="kb", status="completed", ref_no=project_no, name=key,
                      width_mm=w, height_mm=h, sqm=round(w * h / 1e6, 2) if w and h else None,
                      pitch=inputs.get("pixel_pitch_mm"), power_cable=str(actual.get("power_cables") or "") or None,
                      data_cable=str(actual.get("data_cables") or "") or None, imported_from=key, imported_at=utcnow()))
