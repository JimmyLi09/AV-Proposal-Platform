"""CR-19：读图样本库——样本 + 正确答案，每次升级自动重跑，看读图准不准有没有变差。

样本是一张图片（或 PDF）加上人写的正确答案（宽、高、点间距）。可以上传，也可以把「没认出来的文件」一键加进来再补答案。
重跑三种读法：只有 OCR、只有视觉模型、两者合用（平台实际用的）；逐字段算对错——每个字段取排在最前的候选值，和答案一样才算对。
什么时候跑：点「重跑」；新版本第一次启动；换了视觉模型设置；识别写法库另存新版本（CR-20 同步）。
和上一次比：某种读法某个字段认对的变少，标红并列出是哪几张——新版本先不发，人看过再决定。
样本文件另存一份在资料目录 samples/ 下，原件不动。
"""
import shutil
import threading
from pathlib import Path

from fastapi.responses import FileResponse
from fastapi import APIRouter, BackgroundTasks, Depends, Form, HTTPException, Request, UploadFile
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import lines, vision
from ..api import get_db, iso, require_user
from ..extract import fields as extract_fields
from ..extract.run import IMAGE_TYPES, READABLE, extract
from ..i18n import tr
from ..models import AppSetting, ReadSample, SampleRun, SourceFile, User, utcnow
from ..storage import safe_name

router = APIRouter(prefix="/samples")

KINDS = ["cad_screenshot", "site_photo", "render", "sketch", "scan_pdf", "chat_screenshot", "other"]
FIELDS = ["width_mm", "height_mm", "pixel_pitch_mm"]
MODES = ["ocr", "vision", "both"]
RANK = {"high": 0, "medium": 1, "low": 2}
LOCK = threading.Lock()  # 同一时间只跑一轮


class Answer(BaseModel):
    width_mm: float | None = None
    height_mm: float | None = None
    pixel_pitch_mm: float | None = None


def sample_out(s: ReadSample) -> dict:
    return {"id": s.id, "line": s.business_line, "filename": s.filename, "kind": s.kind, "answer": s.answer or {},
            "source_file_id": s.source_file_id, "by": s.creator.name if s.creator else None, "at": iso(s.created_at)}


def _keep(data_dir: Path, name: str, data: bytes) -> str:
    folder = data_dir / "samples"
    folder.mkdir(parents=True, exist_ok=True)
    stem = safe_name(name)
    path, n = folder / stem, 1
    while path.exists():
        path, n = folder / f"{n}-{stem}", n + 1
    path.write_bytes(data)
    return path.relative_to(data_dir).as_posix()


def _clean(answer: dict) -> dict:
    return {k: (int(v) if float(v).is_integer() else v) for k, v in answer.items() if v not in (None, "") and k in FIELDS}


@router.get("")
def list_samples(line: str = "", db: Session = Depends(get_db)):
    line = line or lines.first()
    rows = db.scalars(select(ReadSample).where(ReadSample.business_line == line).order_by(ReadSample.id)).all()
    runs = db.scalars(select(SampleRun).where(SampleRun.business_line == line).order_by(SampleRun.id.desc()).limit(10)).all()
    return {"kinds": KINDS, "fields": FIELDS, "modes": MODES, "items": [sample_out(s) for s in rows],
            "runs": [run_out(r, runs[i + 1] if i + 1 < len(runs) else None) for i, r in enumerate(runs)],
            "running": LOCK.locked()}


@router.post("", status_code=201)
async def add_sample(request: Request, file: UploadFile, line: str = Form(""), kind: str = Form("other"),
                     width_mm: float | None = Form(None), height_mm: float | None = Form(None),
                     pixel_pitch_mm: float | None = Form(None), user: User = Depends(require_user),
                     db: Session = Depends(get_db)):
    line = line or lines.first()
    ext = Path(file.filename or "").suffix[1:].lower()
    if ext not in READABLE or kind not in KINDS or not lines.valid(line):
        raise HTTPException(422, tr("这种文件不能当读图样本", "This file cannot be a reading sample"))
    data = await file.read()
    s = ReadSample(business_line=line, filename=file.filename, file_type=ext, kind=kind, created_by=user.id,
                   stored_path=_keep(request.app.state.data_dir, file.filename, data),
                   answer=_clean({"width_mm": width_mm, "height_mm": height_mm, "pixel_pitch_mm": pixel_pitch_mm}))
    db.add(s)
    db.commit()
    return sample_out(s)


@router.post("/from-file/{file_id}", status_code=201)
def from_file(file_id: int, request: Request, line: str = "", user: User = Depends(require_user), db: Session = Depends(get_db)):
    """「没认出来的文件」一键加成样本（复制一份），答案之后补。同一个文件不重复加。"""
    f = db.get(SourceFile, file_id)
    if f is None:
        raise HTTPException(404, tr("文件不存在", "File not found"))
    if (s := db.scalar(select(ReadSample).where(ReadSample.source_file_id == f.id))) is not None:
        return sample_out(s)
    state = request.app.state
    kind = {"render": "render", "site_photo": "site_photo", "drawing_screenshot": "cad_screenshot",
            "screenshot": "chat_screenshot"}.get((f.vision or {}).get("kind"), "other")
    s = ReadSample(business_line=line or lines.first(), filename=f.filename, file_type=f.file_type, kind=kind,
                   stored_path=_keep(state.data_dir, f.filename, (state.data_dir / f.stored_path).read_bytes()),
                   answer={}, source_file_id=f.id, created_by=user.id)
    db.add(s)
    db.commit()
    return sample_out(s)


@router.get("/{sample_id}/file")
def sample_file(sample_id: int, request: Request, db: Session = Depends(get_db)):
    s = db.get(ReadSample, sample_id)
    if s is None:
        raise HTTPException(404, tr("样本不存在", "Sample not found"))
    return FileResponse(request.app.state.data_dir / s.stored_path, filename=s.filename)


class SampleIn(BaseModel):
    kind: str | None = None
    answer: Answer | None = None


@router.put("/{sample_id}")
def edit_sample(sample_id: int, body: SampleIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    s = db.get(ReadSample, sample_id)
    if s is None:
        raise HTTPException(404, tr("样本不存在", "Sample not found"))
    if body.kind is not None:
        if body.kind not in KINDS:
            raise HTTPException(422, tr("类型不对", "Wrong type"))
        s.kind = body.kind
    if body.answer is not None:
        s.answer = _clean(body.answer.model_dump())
    db.commit()
    return sample_out(s)


@router.delete("/{sample_id}", status_code=204)
def remove_sample(sample_id: int, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """样本是平台自己存的副本（原件在项目里或上传人手上），可以删。"""
    s = db.get(ReadSample, sample_id)
    if s is not None:
        (request.app.state.data_dir / s.stored_path).unlink(missing_ok=True)
        db.delete(s)
        db.commit()


@router.post("/run", status_code=202)
def run(request: Request, background: BackgroundTasks, line: str = "", user: User = Depends(require_user)):
    if LOCK.locked():
        raise HTTPException(409, tr("正在重跑，等这一轮跑完", "A run is in progress"))
    background.add_task(run_all, request.app.state, line or lines.first(), "manual", user.id)
    return {"started": True}


# ---------- 重跑 ----------

def _best(found: list[dict]) -> dict:
    """每个字段排在最前的候选值（置信度高的在前，同置信度按读到的顺序）。"""
    out = {}
    for f in sorted(found, key=lambda x: RANK.get(x["confidence"], 3)):
        out.setdefault(f["field"], f["value"])
    return out


def _right(field: str, got, want) -> bool:
    if got is None or want is None:
        return False
    try:
        return abs(float(got) - float(want)) < (0.01 if field == "pixel_pitch_mm" else 0.5)
    except (TypeError, ValueError):
        return False


def read_one(state, sample: ReadSample, settings: dict | None) -> dict:
    """一张样本三种读法读到的值（每个字段排在最前的那个）。视觉模型只调一次：合用那一遍顺带给出视觉模型自己读到的。
    视觉模型用不上时 vision 一栏记原因，合用 = OCR（平台实际也是这样退回）。"""
    path, rel = state.data_dir / sample.stored_path, f"derived/samples/{sample.id}"
    ocr = {"values": _best(extract(path, sample.file_type, state.data_dir, rel, state.oda, None)["fields"])}
    if settings is None:
        return {"ocr": ocr, "vision": {"values": {}, "skipped": "vision_off"}, "both": ocr}
    if sample.file_type not in IMAGE_TYPES:  # PDF 等平台不送视觉模型
        return {"ocr": ocr, "vision": {"values": {}, "skipped": "not_image"}, "both": ocr}
    r = extract(path, sample.file_type, state.data_dir, rel, state.oda, settings)
    judged = r.get("vision") or {}
    if judged.get("engine") != "vision":
        return {"ocr": ocr, "vision": {"values": {}, "skipped": judged.get("fallback") or "error"}, "both": ocr}
    return {"ocr": ocr, "vision": {"values": _best(vision.fields_of(judged))}, "both": {"values": _best(r["fields"])}}


def score(samples: list[ReadSample], results: dict) -> dict:
    """{读法: {字段: {"right": n, "asked": n, "wrong": [样本 id]}}}——只算有答案的字段。"""
    out = {m: {f: {"right": 0, "asked": 0, "wrong": []} for f in FIELDS} for m in MODES}
    for s in samples:
        for f in FIELDS:
            want = (s.answer or {}).get(f)
            if want is None:
                continue
            for m in MODES:
                got = results.get(str(s.id), {}).get(m, {}).get("values", {}).get(f)
                cell = out[m][f]
                cell["asked"] += 1
                if _right(f, got, want):
                    cell["right"] += 1
                else:
                    cell["wrong"].append(s.id)
    return out


def worse(now: dict, before: dict | None) -> list[dict]:
    """和上一次比，认对的变少的地方。"""
    if not before:
        return []
    out = []
    for m in MODES:
        for f in FIELDS:
            a, b = now[m][f], (before.get(m) or {}).get(f)
            if b and a["right"] < b["right"]:
                out.append({"mode": m, "field": f, "before": b["right"], "now": a["right"],
                            "samples": sorted(set(a["wrong"]) - set(b["wrong"]))})
    return out


def run_out(r: SampleRun, before: SampleRun | None) -> dict:
    return {"id": r.id, "at": iso(r.created_at), "trigger": r.trigger, "version": r.version, "model": r.model,
            "summary": r.summary, "results": r.results, "by": r.creator.name if r.creator else None,
            "worse": worse(r.summary, before.summary if before else None)}


def run_all(state, line: str, trigger: str, user_id: int | None = None) -> int | None:
    """跑一轮，存结果。同一时间只跑一轮；没有样本时不跑。"""
    if not LOCK.acquire(blocking=False):
        return None
    try:
        from ..recognition import load_extra
        with state.Session() as db:
            samples = db.scalars(select(ReadSample).where(ReadSample.business_line == line).order_by(ReadSample.id)).all()
            if not samples:
                return None
            extract_fields.EXTRA.clear()
            extract_fields.EXTRA.update(load_extra(db))
            settings = vision.get_settings(db)
            settings = settings if settings["enabled"] else None
            results = {}
            for s in samples:
                try:
                    results[str(s.id)] = read_one(state, s, settings)
                except Exception as e:  # 一张坏了不影响别的
                    results[str(s.id)] = {m: {"values": {}, "skipped": f"error:{type(e).__name__}"} for m in MODES}
            shutil.rmtree(state.data_dir / "derived" / "samples", ignore_errors=True)
            r = SampleRun(business_line=line, trigger=trigger, version=getattr(state, "version", None) or "dev",
                          model=settings["model"] if settings else None, results=results,
                          summary=score(samples, results), created_by=user_id, created_at=utcnow())
            db.add(r)
            db.commit()
            return r.id
    finally:
        LOCK.release()


def run_in_background(state, trigger: str) -> None:
    """CR-20 同步：换视觉模型、识别写法库新版本、新版本第一次启动时，每条业务线各跑一轮（有样本的）。"""
    def go():
        for line in lines.codes():
            run_all(state, line, trigger)
    threading.Thread(target=go, daemon=True).start()


def on_release(db: Session, state) -> None:
    """安装包版本变了（第一次启动新版本）就重跑一轮；源码运行（没有版本号）不跑。"""
    if not state.version:
        return
    row = db.get(AppSetting, "samples_release")
    if row is not None and row.value.get("version") == state.version:
        return
    if row is None:
        db.add(AppSetting(key="samples_release", value={"version": state.version}))
    else:
        row.value = {"version": state.version}
    db.commit()
    run_in_background(state, "release")
