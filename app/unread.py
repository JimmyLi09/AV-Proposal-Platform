"""「没认出来」清单（开发清单 R1，2026-12-04）。

项目里读完却一个尺寸都没认出（C 级）或读取失败的文件汇总一页：读到的原文、里面像尺寸的写法。
每周看一次就知道该给识别加哪些写法（R3）。只看、不改；原件照旧只读。
"""
import re

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from . import lines
from .api import get_db, iso
from .extract.run import method_label
from .i18n import stored
from .models import Project, SourceFile

router = APIRouter()

# 像尺寸的写法：4480x2560、4480 × 2560、W4480、3200 [1280]、带 mm 的数，单独 3–6 位数
LOOKS = re.compile(r"\d{2,6}(?:\.\d+)?\s*[x×X*]\s*\d{2,6}(?:\.\d+)?|[WwHh]\s*[:=]?\s*\d{3,6}|\d{3,6}\s*\[\s*\d+\s*\]"
                   r"|\d{3,6}(?:\.\d+)?\s*mm|\b\d{3,6}(?:\.\d+)?\b")


def hints(text: str | None, limit: int = 15) -> list[str]:
    """读到的原文里像尺寸的写法（去重，保持出现顺序）。"""
    out = []
    for m in LOOKS.finditer(text or ""):
        s = re.sub(r"\s+", " ", m.group(0)).strip()
        if s not in out:
            out.append(s)
        if len(out) >= limit:
            break
    return out


@router.get("/unread")
def unread(line: str = "", db: Session = Depends(get_db)):
    """line：业务线代码或 all（按项目里方案的业务线；项目还没建方案的算在全部里）。空 = 第一条业务线。"""
    line = line or lines.first()
    files = db.scalars(select(SourceFile).where(SourceFile.removed_at.is_(None), SourceFile.read_status != "reading")
                       .order_by(SourceFile.uploaded_at.desc())).all()
    projects = {p.id: p for p in db.scalars(select(Project)).all()}
    counts = {"A": 0, "B": 0, "C": 0}
    items = []
    for f in files:
        p = projects[f.project_id]
        mine = {x.business_line for x in p.proposals}
        if line != "all" and line not in mine:
            continue
        if f.read_method == "none" and f.read_status != "failed" and f.file_type != "dwg":  # 这类文件本来就不读（例：视频）
            continue
        grade = "C" if f.read_status == "failed" else f.grade or "C"
        counts[grade] = counts.get(grade, 0) + 1
        if grade != "C":
            continue
        prop = next((x for x in p.proposals if line in ("all", x.business_line)), None)
        items.append({"id": f.id, "project": p.name, "project_id": p.id, "proposal_id": prop.id if prop else None,
                      "filename": f.filename, "file_type": f.file_type, "status": f.read_status,
                      "method": method_label(f.read_method), "note": stored(f.read_note), "uploaded_at": iso(f.uploaded_at),
                      "text": (f.read_text or "")[:600], "hints": hints(f.read_text)})
    return {"counts": counts, "items": items}
