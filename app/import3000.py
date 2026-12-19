"""从 Project Platform（3000）一次性迁入 AV 记录（2026-12-19 Jimmy 定：3000 的「AV 方案成本」隐藏，记录搬进 8081）。

只读打开 3000 的数据库（audax.db，mode=ro），不改 3000 的任何东西；两边仍不共用数据库，迁过来的项目按项目编号关联。
每个 AV 项目 → 8081 一个项目；LED / 投影各一个方案（ELV、光伏 8081 还没有这条业务线，列出但不迁）。
05 保存过的配置 → 方案输入，记为「来自 3000」、置信度 medium，进确认关逐个确认后才能计算（数量照旧由 8081 的规则算）。
01 的用途回答照搬；上传过的图纸 / 图片复制一份进项目（原件不动），照常读取。价格、成本、报价不迁（价格是第二步）。
名字或项目编号在 8081 已有的，默认不迁（Dover、Phoenix、Senja 等两边都做过的）。
"""
import json
import sqlite3
import uuid
from pathlib import Path

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from . import lines
from .api import get_db, iso, new_proposal, require_user
from .extract.jobs import read_files
from .i18n import tr
from .models import AppSetting, Project, SourceFile, User, utcnow
from .storage import original_name, safe_name, save_original

router = APIRouter(prefix="/import3000")

LINE = {"led": "LED", "projector": "PJ"}
SCREEN = {"in_fixed": "indoor", "out_fixed": "outdoor", "rental": "rental"}
INSTALL = {"wall": "wall", "hoist": "hanging"}  # steel（钢结构）落地还是挂墙看不出来：不带，确认时填
# 3000 的配置字段 → 8081 的输入；值转换写在 FIELDS 的第三项
FIELDS = {
    "LED": [("led_opening_w", "width_mm", None), ("led_opening_h", "height_mm", None), ("led_pitch", "pixel_pitch_mm", None),
            ("led_view_min", "viewing_distance_m", None), ("led_nits", "brightness_required_nits", None),
            ("led_screen_type", "environment", SCREEN), ("led_install", "installation", INSTALL),
            ("led_maintain", "maintenance", {"front": "front", "rear": "rear"})],
    "PJ": [("prj_image_w", "wall_width_mm", None), ("prj_image_h", "wall_height_mm", None),
           ("prj_ambient_lux", "ambient_lux", None), ("prj_screen_gain", "surface_gain", None),
           ("prj_view_near", "nearest_viewing_m", None)],
}
USAGE = {"play_use": ("usage_play", ("meeting", "ads", "both", "live", "unsure")), "pc_by": ("usage_pc", ("client", "us"))}


def _open(folder: str) -> sqlite3.Connection:
    db = Path(folder) / "audax.db"
    if not folder or not db.is_file():
        raise HTTPException(422, tr(f"没找到 3000 的数据库：{db}", f"Project Platform database not found: {db}"))
    con = sqlite3.connect(f"{db.resolve().as_uri()}?mode=ro", uri=True)  # 只读
    con.row_factory = sqlite3.Row
    return con


def _rows(con, sql: str, *args) -> list[sqlite3.Row]:
    try:
        return con.execute(sql, args).fetchall()
    except sqlite3.OperationalError:  # 旧版 3000 没有这张表 / 这一列
        return []


def _inputs(line: str, cfg: dict) -> dict:
    out = {}
    for src, dst, conv in FIELDS[line]:
        v = cfg.get(src)
        if v in (None, "", []):
            continue
        if conv is not None:
            v = conv.get(v)
        elif not isinstance(v, (int, float)) or isinstance(v, bool):
            v = None
        if v is not None:
            out[dst] = int(v) if isinstance(v, float) and v.is_integer() else v
    return out


def read(folder: str, db: Session) -> list[dict]:
    """3000 里的 AV 项目（有 01 立项记录的），每个列出要迁的内容和是否已在 8081。"""
    con = _open(folder)
    try:
        have_names = {n.casefold() for n in db.scalars(select(Project.name))}
        have_nos = set(db.scalars(select(Project.project_no).where(Project.project_no.is_not(None))))
        out = []
        for inq in _rows(con, "SELECT * FROM av_inquiry ORDER BY created_at"):
            row = con.execute("SELECT data FROM projects WHERE id = ?", (inq["project_id"],)).fetchone()
            if row is None:
                continue
            p = json.loads(row["data"])
            if p.get("archived"):
                continue
            no = str(p["serial"]).zfill(3) if isinstance(p.get("serial"), int) and p["serial"] > 0 else None
            answers = json.loads(inq["answers"]) if "answers" in inq.keys() else {}
            lines_out = []
            for code in json.loads(inq["lines"]):
                line = LINE.get(code)
                cfg = None
                for sql, saved in (("SELECT cfg, created_by AS by FROM av_config WHERE project_id = ? AND line = ? "
                                    "ORDER BY created_at DESC LIMIT 1", True),
                                   ("SELECT cfg, updated_by AS by FROM av_config_draft_u WHERE project_id = ? AND line = ? "
                                    "ORDER BY updated_at DESC LIMIT 1", False)):  # 没保存过就用最近的草稿
                    if r := _rows(con, sql, inq["project_id"], code):
                        cfg = {"values": json.loads(r[0]["cfg"]), "by": r[0]["by"], "saved": saved}
                        break
                lines_out.append({"code": code, "line": line, "inputs": _inputs(line, cfg["values"]) if line and cfg else {},
                                  "config_by": cfg and cfg["by"], "draft": bool(cfg and not cfg["saved"])})
            files = [{"id": f["id"], "name": f["file_name"], "size": f["size"]}
                     for f in _rows(con, "SELECT id, file_name, size FROM av_upload WHERE project_id = ? ORDER BY uploaded_at",
                                    inq["project_id"])]
            exists = p["name"].casefold() in have_names or (no is not None and no in have_nos)
            out.append({"id": inq["project_id"], "name": p["name"], "client": p.get("client") or "", "project_no": no,
                        "location": inq["location"], "notes": inq["notes"], "lines": lines_out, "files": files,
                        "usage": {USAGE[k][0]: v for k, v in answers.items() if k in USAGE and v in USAGE[k][1]},
                        "exists": exists, "importable": any(x["line"] for x in lines_out)})
        return out
    finally:
        con.close()


def _folder(db: Session, given: str | None, state) -> str:
    if given:
        return given.strip()
    row = db.get(AppSetting, "import3000")
    return (row.value.get("folder") if row else None) or state.pm3000_dir or ""


def _remember(db: Session, user: User | None, **value) -> None:
    row = db.get(AppSetting, "import3000")
    value = {**(row.value if row else {}), **value}
    if row is None:
        db.add(AppSetting(key="import3000", value=value, updated_by=user and user.id))
    else:
        row.value, row.updated_by, row.updated_at = value, user and user.id, utcnow()


@router.get("")
def preview(request: Request, folder: str = "", db: Session = Depends(get_db)):
    given = bool(folder.strip())
    folder = _folder(db, folder, request.app.state)
    row = db.get(AppSetting, "import3000")
    done = (row.value.get("done") if row else None) or {}
    if not folder or (not given and not (Path(folder) / "audax.db").is_file()):  # 默认路径不在：页面上填，不报错
        return {"folder": folder, "items": [], "done": done, "missing": bool(folder)}
    items = read(folder, db)
    if given:  # 读得出来就记住这个文件夹，下次打开直接列出
        _remember(db, None, folder=folder)
        db.commit()
    for x in items:
        x["imported"] = done.get(x["id"])
    return {"folder": folder, "items": items, "done": done}


class ImportIn(BaseModel):
    folder: str = Field(min_length=1, max_length=500)
    ids: list[str] = Field(min_length=1)


@router.post("", status_code=201)
def run(body: ImportIn, request: Request, background: BackgroundTasks, user: User = Depends(require_user),
        db: Session = Depends(get_db)):
    state = request.app.state
    items = {x["id"]: x for x in read(body.folder, db)}
    row = db.get(AppSetting, "import3000")
    done = dict((row.value.get("done") if row else None) or {})
    created, file_ids = [], []
    for pid in body.ids:
        x = items.get(pid)
        if x is None or not x["importable"] or pid in done:
            continue
        note = tr(f"从 Project Platform（3000）迁入 · {utcnow():%Y-%m-%d}", f"Moved from Project Platform (3000) · {utcnow():%Y-%m-%d}")
        p = Project(name=x["name"], client=x["client"] or "—", project_no=x["project_no"], location=x["location"],
                    notes="\n".join(s for s in (x["notes"], note) if s), owner_id=user.id, created_by=user.id)
        db.add(p)
        db.flush()
        for ln in x["lines"]:
            if not ln["line"] or not lines.valid(ln["line"]):
                continue
            prop = new_proposal(db, p, ln["line"], None, user)
            rev = prop.revisions[-1]
            where = tr("05 方案配置" + ("（草稿）" if ln["draft"] else ""), "05 configuration" + (" (draft)" if ln["draft"] else ""))
            meta = {k: {"source": "file", "confidence": "medium", "filename": f"3000 · {x['name']}", "location": where,
                        "snippet": f"{k} = {v}"} for k, v in ln["inputs"].items()}
            meta |= {k: {"source": "manual", "confidence": "high", "confirmed_by": "3000", "confirmed_at": iso(utcnow())}
                     for k in x["usage"]}
            rev.inputs, rev.input_meta = {**ln["inputs"], **x["usage"]} or None, meta or None
        for f in x["files"]:
            src = Path(body.folder) / "av-files" / str(f["id"]) / f["name"]
            if not src.is_file():
                continue
            name = original_name(f["name"])
            rel = f"files/{p.id}/{uuid.uuid4().hex}/{safe_name(name)}"
            with open(src, "rb") as fh:
                sha, size = save_original(state.data_dir, rel, fh)
            ext = name.rpartition(".")[2].lower() if "." in name else ""
            sf = SourceFile(project_id=p.id, filename=name, file_type=ext[:20], stored_path=rel, sha256=sha, size=size,
                            uploaded_by=user.id, read_status="reading")
            db.add(sf)
            db.flush()
            file_ids.append(sf.id)
        db.flush()
        done[pid] = {"project_id": p.id, "proposal_id": p.proposals[0].id if p.proposals else None,
                     "at": iso(utcnow()), "by": user.name}
        created.append({"id": pid, "project_id": p.id, "name": p.name})
    _remember(db, user, folder=body.folder, done=done)
    db.commit()
    if file_ids:
        background.add_task(read_files, state, file_ids)
    return {"created": created, "count": len(created),
            "total_projects": db.scalar(select(func.count(Project.id)))}
