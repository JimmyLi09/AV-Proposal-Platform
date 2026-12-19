from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from ..api import get_db, require_user
from ..i18n import tr
from ..models import KbProject, ProductLibraryVersion, RuleSetVersion, User
from ..versions import check_base, history, latest, next_label, version_out
from .engine import LINES, calculate, display_text, load_seed, validate
from .expr import ExprError

router = APIRouter(prefix="/rules")


SEED_VERSION = {"LED": "v1.3", "PJ": "v1.5"}  # 投影：P1–P17（v1.4）+ 多面 P18–P22（v1.5，CR-7）
SEED_REASON = {"LED": "初始版本（平台方案 V1，2026-10-14）", "PJ": "初始版本（投影 P1–P22，CR-7）"}


def ensure_seed(db: Session) -> None:
    """每条业务线第一次启动时写入初始规则集（方案 V1 的 v1.3）。"""
    for line in LINES:
        if db.scalar(select(RuleSetVersion.id).where(RuleSetVersion.business_line == line)) is None:
            content, _ = load_seed(line)
            db.add(RuleSetVersion(business_line=line, version=SEED_VERSION[line], content=content, reason=SEED_REASON[line]))
    db.commit()


def checked(content: dict, base: RuleSetVersion) -> dict:
    try:
        if content.get("business_line") != base.business_line:
            raise ExprError(tr("业务线不对", "Wrong business line"))
        validate(content, base.content)
    except ExprError as e:
        raise HTTPException(422, str(e))
    except (KeyError, TypeError, AttributeError):
        raise HTTPException(422, tr("规则内容格式不对", "Rule content is malformed"))
    return content


@router.get("/{line}")
def get_latest(line: str, db: Session = Depends(get_db)):
    v = latest(db, RuleSetVersion, line)
    return version_out(v) | {"product_fed": LINES[line]["product_fed"], "text": display_text(v.content)}


@router.get("/{line}/versions")
def list_versions(line: str, db: Session = Depends(get_db)):
    latest(db, RuleSetVersion, line)
    return [version_out(v, content=False) for v in history(db, RuleSetVersion, line)]


@router.get("/{line}/versions/{version_id}")
def get_version(line: str, version_id: int, db: Session = Depends(get_db)):
    v = db.get(RuleSetVersion, version_id)
    if v is None or v.business_line != line:
        raise HTTPException(404, tr("规则版本不存在", "Rule version not found"))
    return version_out(v)


@router.get("/{line}/sample")
def get_sample(line: str, db: Session = Depends(get_db)):
    latest(db, RuleSetVersion, line)
    return load_seed(line)[1]


class SaveIn(BaseModel):
    base_id: int
    reason: str = Field(min_length=1, max_length=500)
    content: dict


@router.post("/{line}", status_code=201)
def save_version(line: str, body: SaveIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    base = latest(db, RuleSetVersion, line)
    check_base(base, body.base_id, body.content)
    v = RuleSetVersion(business_line=line, version=next_label(base.version), content=checked(body.content, base),
                       reason=body.reason.strip(), created_by=user.id)
    db.add(v)
    db.commit()
    return version_out(v)


class RunIn(BaseModel):
    inputs: dict
    version_id: int | None = None  # 不填 = 最新版本
    content: dict | None = None  # 试算未保存的修改


@router.post("/{line}/run")
def run_rules(line: str, body: RunIn, db: Session = Depends(get_db)):
    base = latest(db, RuleSetVersion, line)
    if body.content is not None:
        content = checked(body.content, base)
    elif body.version_id is not None:
        content = get_version(line, body.version_id, db)["content"]
    else:
        content = base.content
    library = latest(db, ProductLibraryVersion, line)
    return calculate(content, library.content, body.inputs) | {"library_version": library.version}


class StandardIn(BaseModel):
    content: dict | None = None  # 没保存的修改；不填 = 只看当前版本


@router.post("/{line}/standard-check")
def standard_check(line: str, body: StandardIn, db: Session = Depends(get_db)):
    """CR-20：标准答案回归——资料库里标成标准答案的以往项目，用当前版本和这次的修改各算一遍，逐条和实际数量比。
    修改后认对的变少就是变差，保存前要看清楚（不阻断：系数本来就可能要调）。"""
    from ..knowledge.learn import compare
    base = latest(db, RuleSetVersion, line)
    draft = checked(body.content, base) if body.content is not None else base.content
    library = latest(db, ProductLibraryVersion, line).content
    out = []
    for p in db.scalars(select(KbProject).where(KbProject.missing.is_(False)).order_by(KbProject.key)):
        if not p.record or p.record["line"] != line or not (p.standard_manual or p.standard_list):
            continue
        now, new = compare(p.record, base.content, library), compare(p.record, draft, library)
        if now["skipped"]:
            continue
        rows = [{"name": a["name"], "rule_id": a["rule_id"], "actual": a["actual"], "now": a["rule"], "new": b["rule"],
                 "match_now": a["match"], "match_new": b["match"]} for a, b in zip(now["rows"], new["rows"])]
        out.append({"key": p.key, "project_no": p.project_no, "rows": rows,
                    "now": sum(r["match_now"] for r in rows), "new": sum(r["match_new"] for r in rows), "total": len(rows)})
    worse = [x["key"] for x in out if x["new"] < x["now"]]
    return {"version": base.version, "projects": out, "worse": worse}
