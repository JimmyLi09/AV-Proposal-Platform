"""识别写法库（开发清单 R3）与「从确认中学」（R2），2026-12-04。

R3：每条业务线一份「额外认得的栏名写法」，界面可改、每次保存另存新版本；读文件时和内置写法一起用，
    用加的写法读到的值给 medium，照样要在确认关逐项确认。
R2：在 02–04 手改一个字段的值时，到这个项目读到的原文里找这个数，取它前面的栏名写法（例「LED 屏宽度：4480」→「LED 屏宽度」），
    作为建议放进资料库「学到的内容 · 待确认」。人采用后才加进识别写法库（新版本）；撤销会再去掉。
"""
import copy
import hashlib
import re

from fastapi import APIRouter, Depends, HTTPException, Request
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from .api import get_db, require_user
from .extract import fields as F
from .i18n import text, tr
from .models import KbItem, Project, Proposal, RecognitionVersion, RuleSetVersion, User
from . import lines
from .versions import check_base, history, latest, next_label, version_out

router = APIRouter()
# 学的时候值要在常见范围里（打字打到一半的「44」不去找）
RANGES = {"width_mm": (300, 100000), "height_mm": (300, 100000), "pixel_pitch_mm": (0.5, 20),
          "brightness_required_nits": (100, 10000), "signal_sources": (1, 64)}


def ensure_seed(db: Session) -> None:
    for line in lines.codes():
        if db.scalar(select(RecognitionVersion).where(RecognitionVersion.business_line == line)) is None:
            db.add(RecognitionVersion(business_line=line, version="v1.0", content={"labels": {}},
                                      reason="空的识别写法库：内置写法之外，人加的写法放这里"))
    db.commit()


def load_extra(db: Session) -> dict[str, list[str]]:
    """两条业务线的写法合在一起（读文件时还不知道是哪条业务线的方案用）。"""
    out: dict[str, list[str]] = {}
    for line in lines.codes():
        row = db.scalars(select(RecognitionVersion).where(RecognitionVersion.business_line == line)
                         .order_by(RecognitionVersion.id.desc())).first()
        for field, words in ((row.content if row else {}).get("labels") or {}).items():
            out.setdefault(field, [])
            out[field] += [w for w in words if w not in out[field]]
    return out


def _fields(db: Session, line: str) -> list[dict]:
    defs = latest(db, RuleSetVersion, line).content["inputs"]
    return [{"name": d["name"], "label": text(d["label"])} for d in defs if d["name"] in F.LEARNABLE]


def _validate(content: dict, allowed: set[str]) -> dict:
    labels = content.get("labels")
    if not isinstance(labels, dict) or set(labels) - allowed:
        raise HTTPException(422, tr("字段不对", "Unknown field"))
    clean = {}
    for field, words in labels.items():
        if not isinstance(words, list) or not all(isinstance(w, str) for w in words):
            raise HTTPException(422, tr("写法要是文字", "Wordings must be text"))
        words = [w.strip() for w in words if w.strip()]
        if any(len(w) < 2 or len(w) > 40 or re.search(r"\d", w) for w in words):
            raise HTTPException(422, tr("每个写法 2–40 个字，不能有数字", "Each wording is 2–40 characters, no digits"))
        if words:
            clean[field] = list(dict.fromkeys(words))
    return {"labels": clean}


@router.get("/recognition/{line}")
def get_wordings(line: str, db: Session = Depends(get_db)):
    if not lines.valid(line):
        raise HTTPException(404)
    return version_out(latest(db, RecognitionVersion, line)) | {
        "fields": _fields(db, line), "versions": [version_out(v, False) for v in history(db, RecognitionVersion, line)]}


class SaveIn(BaseModel):
    base_id: int
    content: dict
    reason: str = ""


@router.post("/recognition/{line}", status_code=201)
def save_wordings(line: str, body: SaveIn, request: Request, user: User = Depends(require_user), db: Session = Depends(get_db)):
    if not lines.valid(line):
        raise HTTPException(404)
    base = latest(db, RecognitionVersion, line)
    content = _validate(body.content, {f["name"] for f in _fields(db, line)})
    check_base(base, body.base_id, content)
    v = RecognitionVersion(business_line=line, version=next_label(base.version), content=content,
                           reason=body.reason.strip(), created_by=user.id)
    db.add(v)
    db.commit()
    from .knowledge.samples import run_in_background
    run_in_background(request.app.state, "wordings")  # CR-19：写法库新版本 → 读图样本重跑
    return version_out(v)


# ---- R2：从确认中学 ----

def _known(field: str, label: str) -> bool:
    """内置写法或库里已经认得这个写法。"""
    pats = [F.LABELS.get(field)] + [re.escape(w) for w in F.EXTRA.get(field) or []]
    return any(p and re.fullmatch(rf"(?:{p})", label, re.I) for p in pats) or (
        bool(F.LABELS.get(field)) and bool(re.search(rf"(?:{F.LABELS[field]})\s*$", label, re.I)))


def learn(db: Session, prop: Proposal, changed: dict) -> None:
    """changed：这次手改的 {字段: 值}。在项目读到的原文里找这个数前面的栏名写法，作为建议（kind = label）。"""
    project = db.get(Project, prop.project_id)
    files = [f for f in project.files if f.removed_at is None and f.read_text]
    if not files:
        return
    extra = load_extra(db)
    F.EXTRA.clear()
    F.EXTRA.update(extra)
    for field, value in changed.items():
        lo, hi = RANGES.get(field, (None, None))
        if lo is None or not isinstance(value, (int, float)) or isinstance(value, bool) or not lo <= value <= hi:
            continue
        n = int(value) if float(value).is_integer() else value
        forms = {str(n)} | ({f"{n:,}"} if isinstance(n, int) and n >= 1000 else set())
        for f in files:
            for form in forms:
                m = re.search(rf"([^\d\n:：=,;；|]{{2,20}}?)\s*[:：=]?\s*(?<![\d.,]){re.escape(form)}(?![\d.]|,\d)", f.read_text)
                if not m:
                    continue
                label = m.group(1).strip(" -–·()（）[]【】")
                if len(label) < 2 or _known(field, label):
                    continue
                print_ = hashlib.sha256(f"label|{prop.business_line}|{field}|{label.lower()}".encode()).hexdigest()
                if db.scalar(select(KbItem).where(KbItem.fingerprint == print_)):
                    continue
                line_text = f.read_text[max(0, m.start() - 20):m.end() + 20].replace("\n", " ")
                db.add(KbItem(kind="label", business_line=prop.business_line, fingerprint=print_,
                              payload={"field": field, "words": label, "value": n, "project": project.name,
                                       "file": f.filename},
                              location=f"{project.name} · {f.filename}", snippet=line_text, confidence="medium"))
                break


def adopt(db: Session, i: KbItem, user: User) -> dict:
    base = latest(db, RecognitionVersion, i.business_line)
    content = copy.deepcopy(base.content)
    words = content["labels"].setdefault(i.payload["field"], [])
    if i.payload["words"] not in words:
        words.append(i.payload["words"])
    v = RecognitionVersion(business_line=i.business_line, version=next_label(base.version), content=content,
                           created_by=user.id, reason=f"资料库 #{i.id}：从确认中学到的写法「{i.payload['words']}」")
    db.add(v)
    return {"target": "recognition", "version": v.version}


def undo(db: Session, i: KbItem, user: User) -> None:
    base = latest(db, RecognitionVersion, i.business_line)
    content = copy.deepcopy(base.content)
    words = content["labels"].get(i.payload["field"]) or []
    if i.payload["words"] in words:
        words.remove(i.payload["words"])
        if not words:
            content["labels"].pop(i.payload["field"])
        db.add(RecognitionVersion(business_line=i.business_line, version=next_label(base.version), content=content,
                                  created_by=user.id, reason=f"撤销资料库 #{i.id}"))


