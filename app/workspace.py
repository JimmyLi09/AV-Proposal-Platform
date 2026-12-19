"""Proposal 工作页：确认输入（确认关）→ 产品库推荐 → 规则计算 → 客户版 BOQ（不含价格）。

CR-9 起：编辑都自动存在最新的草稿 Rev 上（不生成新 Rev）；保存为正式版本后内容不再改，再改就自动开下一个草稿；
05 方案配置用 04 带过来的输入（pulled）；规则、产品库、模板用建项时绑定的版本，手动升级才换（见 app/flow.py）。
"""
import copy
from typing import Literal
from urllib.parse import quote

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from .api import current_user, file_out, get_db, iso, proposal_out, require_user
from . import drawing_export, pj_drawings
from .boq import build, build_multi, to_xlsx
from .completeness import completeness
from .drawing import build as build_drawing
from .drawing import build_faces
from .i18n import stored, text, tr, unit, use
from .models import (ExtractedField, ProductLibraryVersion, Project, Proposal, Revision, RuleSetVersion, TemplateVersion,
                     User, utcnow)
from .knowledge.similar import similar
from .knowledge.cases import similar_cases
from . import lines, recognition
from .rules import multiface
from .rules.engine import LINES, calculate
from .storage import safe_name
from .templates.content import UNITS
from .products.library import accessory_names
from .versions import latest

router = APIRouter(prefix="/proposals")


def get_proposal(db: Session, proposal_id: int) -> Proposal:
    p = db.get(Proposal, proposal_id)
    if p is None:
        raise HTTPException(404, tr("方案不存在", "Proposal not found"))
    return p


RANK = {"high": 0, "medium": 1, "low": 2}


# 多面屏时尺寸在分面里填（CR-7），整屏的这几个字段不在确认表里，也就不该挡确认关
FACE_FIELDS = {"width_mm", "height_mm", "wall_width_mm"}


def pending(rev) -> list[str]:
    """确认关：从文件读到、置信度为 medium / low，或几份文件读到的值不一样（CR-7），还没人确认的字段。
    多面屏时不算整屏宽 / 高（2026-11-20：界面里看不到这两个字段，却一直卡「还有 2 个字段需要确认」）。"""
    hidden = FACE_FIELDS if multiface.is_multi(rev.inputs or {}) else set()
    return [k for k, m in (rev.input_meta or {}).items()
            if k not in hidden and m.get("source") == "file" and (m.get("confidence") != "high" or m.get("conflict"))
            and not m.get("confirmed_by")]


# 读文件认出的是通用的屏宽 / 屏高；投影方案里对应墙宽 / 墙高


def field_of(prop: Proposal, field: str) -> str:
    return lines.get(prop.business_line).field_alias.get(field, field)


LOCKED = ("review", "approved")  # 审核中、已批准：锁定（第 6 步）
VERSIONED = {"rules": (RuleSetVersion, "rules_id"), "library": (ProductLibraryVersion, "library_id"),
             "template": (TemplateVersion, "template_id")}
# 一个版本的内容：开下一个草稿时整份复制；草稿和正式版本比的也是这些
COPIED = ("inputs", "input_meta", "cabinet_id", "boq_edits", "drawing_edits", "overrides", "annotations", "deck", "pulled",
          "rules_id", "library_id", "template_id")


def used_versions(db: Session, prop: Proposal, rev) -> dict:
    """计算用的规则、产品库、模板版本：锁定的 Rev 用锁定时的版本（永不跟着新版本变），
    否则用建项时绑定的版本（CR-9，手动升级才换）；没有绑定的（老数据）用最新版本。"""
    if rev.locked:
        return {"rules": db.get(RuleSetVersion, rev.locked["rules_id"]),
                "library": db.get(ProductLibraryVersion, rev.locked["library_id"]),
                "template": db.get(TemplateVersion, rev.locked["template_id"])}
    return {part: db.get(model, getattr(rev, col)) if getattr(rev, col) else latest(db, model, prop.business_line)
            for part, (model, col) in VERSIONED.items()}


def bind_latest(db: Session, line: str) -> dict:
    """建项时绑定当时最新的规则、产品库、模板版本。"""
    return {col: latest(db, model, line).id for model, col in VERSIONED.values()}


def calc_inputs(rev) -> tuple[dict | None, bool]:
    """05 方案配置用的输入：04 带过来的（pulled）；还没带过的直接用确认后的输入，未确认的字段不能进入计算。"""
    if rev.pulled:
        return rev.pulled["inputs"], bool(rev.pulled["inputs"])
    return rev.inputs, bool(rev.inputs) and not pending(rev)


def compute(db: Session, prop: Proposal, rev=None) -> tuple[dict, dict | None]:
    rev = rev or prop.revisions[-1]
    used = used_versions(db, prop, rev)
    rules, library = used["rules"], used["library"]
    inputs, ready = calc_inputs(rev)
    overrides = {k: o["value"] for k, o in (rev.overrides or {}).items()}  # 手动覆盖（CR-5）
    result = calculate(rules.content, library.content, inputs, rev.cabinet_id, overrides) if ready else None
    return used, result


def _log(rev: Revision, action: str, user: User, note="") -> None:
    rev.history = [*(rev.history or []), {"action": action, "by": user.name, "at": iso(utcnow()), "note": note}]


def editable(db: Session, prop: Proposal, user: User) -> Revision:
    """要改的 Rev（CR-9）：最新的是草稿就改它；最新的是正式版本（已保存、审核中、已批准、已退回）就自动开下一个草稿，
    复制全部内容，正式版本不变。记下最近更新的人和时间。"""
    prop.updated_at, prop.editor = utcnow(), user
    base = prop.revisions[-1]
    if base.saved_at is None:
        return base
    rev = Revision(proposal_id=prop.id, rev_no=base.rev_no + 1, author_id=user.id,
                   **{k: copy.deepcopy(getattr(base, k)) for k in COPIED})
    _log(rev, "created", user, {"zh": f"从 v{base.rev_no} 自动开草稿", "en": f"Draft opened from v{base.rev_no}"})
    if base.status in LOCKED or (base.history or [{}])[-1].get("action") == "send_back":
        prop.reached = min(prop.reached, 3)  # 提交过的版本再改：要回 05 / 06 保存新版本再提交
    db.add(rev)
    db.flush()
    db.refresh(prop)
    refresh_status(db, prop)
    db.info["opened"] = rev.rev_no  # 顶栏提示「已自动开 vN 草稿」
    return rev


def client_boq(db: Session, prop: Proposal, used: dict, result: dict | None, edits: dict | None) -> dict | None:
    if not result or not result["rules"]:
        return None
    names = {"proposal_name": prop.name, "project_name": db.get(Project, prop.project_id).name,
             **accessory_names(used["library"].content, result["values"])}
    if result.get("faces") and lines.get(prop.business_line).has(lines.BOQ_PER_FACE):  # 多面屏：每面一组（CR-7）
        if not result["multi"]["totals"]:
            return None
        faces = [(f["id"], f"{f['id']} · {f.get('name') or ''}".strip(" ·"), f["boq_context"] | names) for f in result["faces"]]
        return build_multi(used["template"].content, faces, tr("共用", "Shared"), result["values"] | names, multiface.POOLED,
                           edits, multiface.WHOLE)
    return build(used["template"].content, result["values"] | names, edits, set(result["manual"]))


REF_SKIP = {"width_mm", "height_mm", "nearest_viewing_m", "signal_run_m"}


def candidates(db: Session, prop: Proposal) -> dict[str, list]:
    """项目文件里认出的候选值，按置信度排（同置信度按文件上传顺序）。"""
    out: dict[str, list] = {}
    for f in db.get(Project, prop.project_id).files:
        if f.intent == "other":  # CR-14：人确认「只是资料」的图不进方案
            continue
        for x in f.extracted:
            if f.intent == "ref" and x.field in REF_SKIP:  # 参考效果：尺寸按现场，图上的尺寸不用
                continue
            out.setdefault(field_of(prop, x.field), []).append(
                {"id": x.id, "value": x.value, "confidence": x.confidence, "file_id": f.id, "filename": f.filename,
                 "location": stored(x.location), "snippet": x.snippet, "crop": bool(x.crop_path)})
    for items in out.values():
        items.sort(key=lambda c: RANK[c["confidence"]])
    return out


def refresh_status(db: Session, prop: Proposal, rev=None) -> None:
    rev = rev or prop.revisions[-1]
    if rev.status in LOCKED:
        return
    if pending(rev) and not rev.pulled:
        rev.status = "confirming"
        return
    _, result = compute(db, prop, rev)
    # 多面屏 S7：资料对不上。D4（2026-12-04）起系统先选一份接着算（待确定），没选出的才挡
    if result and multiface.unpicked(result.get("multi", {}).get("conflicts")):
        rev.status = "confirming"
        return
    complete = result and result["rules"] and not any(r["missing"] or r["error"] for r in result["rules"])
    rev.status = "calculated" if complete else "draft"


BASIS_RULES = ["F3", "F4", "F5", "F6", "F7", "W1", "F9"]


def drawing_of(used: dict, result: dict | None, edits: dict | None) -> dict | None:
    """拼接与线路图（CR-3），带计算依据表；和技术方案、DXF 说明栏用同一份数据。"""
    if not result or not result["rules"]:
        return None
    params = {p["name"]: p["value"] for p in used["rules"].content["params"]}
    cabinet = (result.get("recommendation") or {}).get("cabinet") or {}
    if result.get("multi"):  # 多面 LED 屏：一张展开总图，每面按自己的 W1 接线，编号整屏连续（多面投影没有这张图）
        led = lines.get(used["rules"].content["business_line"]).has(lines.WIRING_DRAWING)
        d = build_faces(result["faces"], result["values"], params, edits, cabinet.get("cabinet_max")) if led and result["faces"] else None
        if d:
            d["canvas_px"] = result["multi"]["totals"]["canvas_px"]
            d["basis"] = [{"item": f"{f['id']} · {r['title']}", "formula": r["trace"], "rule": r["id"], "result": r["display"]}
                          for f in result["faces"] for r in f["rules"] if r["id"] in BASIS_RULES]
        return d
    d = build_drawing(result["values"], result["values"], params, edits, set(result["manual"]), cabinet.get("cabinet_max"))
    if d:
        d["basis"] = [{"item": r["title"], "formula": r["trace"], "rule": r["id"],
                       "result": r["display"] + (tr("（手动）", " (manual)") if r["manual"] else "")}
                      for r in result["rules"] if r["id"] in BASIS_RULES]
    return d


def projection_of(prop: Proposal, used: dict, result: dict | None, rev) -> dict | None:
    """投影专属图（第 8 步）的数据：立面融合区、平面机位、剖面遮挡共用。多面投影每面按自己的结果画（P18–P22）。"""
    if not lines.get(prop.business_line).has(lines.PROJECTION_DRAWINGS) or not result or not result["rules"]:
        return None
    params = {p["name"]: p["value"] for p in used["rules"].content["params"]}
    manual = {k for k, m in (rev.input_meta or {}).items() if m.get("source") == "manual"}
    if result.get("multi"):
        if not result["multi"]["totals"]:  # 还有面没算出来
            return None
        return pj_drawings.data_faces(result["faces"], result["values"], params, manual, result["multi"]["shape"],
                                      result["multi"]["corners"])
    return pj_drawings.data(result["values"], params, manual)


def view(db: Session, prop: Proposal, rev=None) -> dict:
    from .flow import flow_view, project_brief
    from .review import review_view
    rev = rev or prop.revisions[-1]
    used, result = compute(db, prop, rev)
    out = {
        "proposal": proposal_out(prop),
        "project": project_brief(db, prop),
        "rev": {"rev_no": rev.rev_no, "status": rev.status, "inputs": rev.inputs or {}, "cabinet_id": rev.cabinet_id,
                "input_meta": {k: m | ({"location": stored(m["location"])} if m.get("location") else {})
                               for k, m in (rev.input_meta or {}).items()},
                "annotations": rev.annotations or {}},
        "pending": pending(rev),
        "files": [file_out(f) for f in db.get(Project, prop.project_id).files],
        "removed_files": [file_out(f) for f in db.get(Project, prop.project_id).removed_files],
        "candidates": candidates(db, prop),
        "rules_version": used["rules"].version,
        "library_version": used["library"].version,
        "template_version": used["template"].version,
        "input_defs": [d | {"label": text(d["label"]), "unit": unit(d.get("unit"))} for d in used["rules"].content["inputs"]],
        "product_fed": LINES[prop.business_line]["product_fed"],
        "result": result,
        "boq": _usage_boq(client_boq(db, prop, used, result, rev.boq_edits), rev.inputs or {}),
        "drawing": drawing_of(used, result, rev.drawing_edits),
        "projection": projection_of(prop, used, result, rev),
        # 资料齐全度（第 8 步 · 投影）：拿到了哪些图，A / B / C 级；不是 A 级时风险与假设自动加一条
        "completeness": completeness(rev.inputs) if lines.get(prop.business_line).has(lines.COMPLETENESS) else None,
        "overridable": LINES[prop.business_line]["overridable"],
        "overrides": manual_list(rev, result),
        "shapes": multiface.SHAPES[prop.business_line],
        "shape_guess": multiface.guess_shape(prop.business_line, " ".join(
            f.read_text or "" for f in db.get(Project, prop.project_id).files)),
        "similar": similar(db, prop, rev.inputs or {}),  # 相似以往项目（CR-8）
        "similar_cases": similar_cases(db, prop.business_line, rev.inputs or {}),  # 历史案例里最像的屏（CR-16）
    }
    out |= review_view(db, prop, rev, out)
    # 05 → 06 的关卡只看自动分组（见 flow.gate_design）；有手动调整时另算一份，只给关卡用，不放进返回结果
    edited = any((rev.drawing_edits or {}).values())
    out["drawing_auto"] = drawing_of(used, result, None) if edited else out["drawing"]
    out |= flow_view(db, prop, rev, out)
    del out["drawing_auto"]
    return out


def manual_list(rev, result: dict | None) -> list[dict]:
    """手动覆盖清单（审核时逐项列出）：规则值 → 手动值 · 原因 · 修改人 · 时间。"""
    if not result:
        return []
    out = []
    for r in result["rules"]:
        for ln in r["lines"]:
            if ln.get("manual"):
                o = rev.overrides[ln["name"]]
                out.append({"rule": r["id"], "title": r["title"], "name": ln["name"], "unit": ln.get("unit", ""),
                            "rule_value": ln["rule_value"], "rule_display": ln["rule_display"],
                            "value": ln["value"], "display": ln["display"],
                            "reason": o["reason"], "by": o["by"], "at": o["at"]})
    return out


def get_rev(prop: Proposal, rev_no: int | None):
    if rev_no is None:
        return prop.revisions[-1]
    rev = next((r for r in prop.revisions if r.rev_no == rev_no), None)
    if rev is None:
        raise HTTPException(404, tr(f"没有 Rev {rev_no}", f"Rev {rev_no} not found"))
    return rev


@router.get("/{proposal_id}")
def read(proposal_id: int, rev: int | None = None, db: Session = Depends(get_db)):
    prop = get_proposal(db, proposal_id)
    return view(db, prop, get_rev(prop, rev))


class InputsIn(BaseModel):
    inputs: dict
    cabinet_id: str | None = None


# CR-17：01 的两问（从 3000 搬来）。存在 Rev 的输入里，跟着 Rev 锁定；不用确认（是立项时问清楚的用途）。
USAGE = {"usage_play": ("meeting", "ads", "both", "live", "unsure"), "usage_pc": ("client", "us")}


def allowed_inputs(db: Session, prop: Proposal) -> set[str]:
    rules = used_versions(db, prop, prop.revisions[-1])["rules"]
    return (({i["name"] for i in rules.content["inputs"]} - set(LINES[prop.business_line]["product_fed"]))
            | multiface.MULTI_KEYS | set(USAGE))


def _usage_boq(boq: dict | None, inputs: dict) -> dict | None:
    """CR-17：播控电脑那一行跟着 01 的回答走——我们报：去掉「Client may provide」；客户自备：不进 BOQ；没回答：照模板。"""
    pc = inputs.get("usage_pc")
    if not boq or pc not in USAGE["usage_pc"]:
        return boq
    rows = []
    for r in boq["rows"]:
        if r["key"].split(":")[-1] == "server_pc" and not r.get("manual"):
            if pc == "client":
                continue
            r = r | {"note": ""}
        rows.append(r)
    for n, r in enumerate(rows, 1):
        r["no"] = n
    return boq | {"rows": rows}


def confirmed_by(user: User) -> dict:
    return {"confirmed_by": user.name, "confirmed_at": iso(utcnow())}


@router.put("/{proposal_id}/inputs")
def save_inputs(proposal_id: int, body: InputsIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """手工录入 / 改值：改过的字段记为手填，等于录入人已确认。"""
    prop = get_proposal(db, proposal_id)
    rev = editable(db, prop, user)
    if unknown := set(body.inputs) - allowed_inputs(db, prop):
        raise HTTPException(422, tr("不认识的输入：", "Unknown inputs: ") + ", ".join(sorted(unknown)))
    old, meta = rev.inputs or {}, dict(rev.input_meta or {})
    for k in set(old) | set(body.inputs):
        if body.inputs.get(k) in (None, "", []):
            meta.pop(k, None)
        elif body.inputs[k] != old.get(k):
            meta[k] = {"source": "manual", "confidence": "high"} | confirmed_by(user)
    changed = {k: v for k, v in body.inputs.items() if v != old.get(k) and v not in (None, "", [])}
    rev.inputs, rev.input_meta, rev.cabinet_id = body.inputs, meta, body.cabinet_id
    refresh_status(db, prop)
    recognition.learn(db, prop, changed)  # R2：手改的值在原文里有、写法没认出来 → 建议加进识别写法库（人采用后才加）
    db.commit()
    return view(db, prop)


def _use(rev, field: str, x: ExtractedField, items: list[dict]) -> None:
    """用文件里认出的值。几份文件读到的值不一样时标 conflict，即使置信度高也要人确认（CR-7 / Phoenix Sea）。"""
    rev.inputs = {**(rev.inputs or {}), field: x.value}
    rev.input_meta = {**(rev.input_meta or {}), field: {
        "source": "file", "confidence": x.confidence, "extracted_id": x.id, "filename": x.source_file.filename,
        "location": x.location, "snippet": x.snippet, "confirmed_by": None,
        "conflict": len({repr(c["value"]) for c in items}) > 1}}


@router.post("/{proposal_id}/fill-from-files")
def fill_from_files(proposal_id: int, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """用文件里认出的值填入还空着的字段（不覆盖已填的值）；medium / low 的要逐项确认。"""
    prop = get_proposal(db, proposal_id)
    rev = editable(db, prop, user)
    allowed = allowed_inputs(db, prop)
    for field, items in candidates(db, prop).items():
        if field in allowed and (rev.inputs or {}).get(field) in (None, "", []):
            _use(rev, field, db.get(ExtractedField, items[0]["id"]), items)
    refresh_status(db, prop)
    db.commit()
    return view(db, prop)


class PickIn(BaseModel):
    extracted_id: int


@router.post("/{proposal_id}/pick")
def pick(proposal_id: int, body: PickIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """多个文件读到不同的值时，选用其中一个。"""
    prop = get_proposal(db, proposal_id)
    rev = editable(db, prop, user)
    x = db.get(ExtractedField, body.extracted_id)
    field = field_of(prop, x.field) if x else None
    if x is None or x.source_file.project_id != prop.project_id or field not in allowed_inputs(db, prop):
        raise HTTPException(404, tr("候选值不存在", "Candidate value not found"))
    _use(rev, field, x, candidates(db, prop)[field])
    refresh_status(db, prop)
    db.commit()
    return view(db, prop)


class ConfirmIn(BaseModel):
    field: str


@router.post("/{proposal_id}/confirm")
def confirm(proposal_id: int, body: ConfirmIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """确认关：逐项确认，记录确认人和时间。"""
    prop = get_proposal(db, proposal_id)
    rev = editable(db, prop, user)
    meta = dict(rev.input_meta or {})
    if body.field not in meta:
        raise HTTPException(404, tr("这个字段没有待确认的值", "This field has no value awaiting confirmation"))
    meta[body.field] = meta[body.field] | confirmed_by(user)
    rev.input_meta = meta
    refresh_status(db, prop)
    db.commit()
    return view(db, prop)


class BoqRowIn(BaseModel):
    title: str | None = Field(None, max_length=300)
    specs: list[str] | None = Field(None, max_length=20)
    qty: float | None = Field(None, ge=0)
    reason: str = Field("", max_length=500)


class BoqAddedIn(BaseModel):
    key: str | None = Field(None, max_length=40)
    title: str = Field(min_length=1, max_length=300)
    specs: list[str] = Field(default_factory=list, max_length=20)
    qty: float = Field(ge=0)
    unit: Literal[tuple(UNITS)]


class BoqIn(BaseModel):
    group: str | None = Field(None, max_length=300)
    rows: dict[str, BoqRowIn] = {}
    added: list[BoqAddedIn] = []


def _num(v: float):
    return int(v) if float(v).is_integer() else v


class OverridesIn(BaseModel):
    values: dict[str, float | None]  # 结果名 → 手动值；空 = 恢复规则值
    reason: str = Field("", max_length=500)


@router.put("/{proposal_id}/overrides")
def save_overrides(proposal_id: int, body: OverridesIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """推荐结果手动覆盖（CR-5）：填新值 + 原因（必填）；空值或改回规则值 = 恢复。规则结果本身不改，手动值随 Rev 保存。"""
    prop = get_proposal(db, proposal_id)
    rev = editable(db, prop, user)
    _, result = compute(db, prop)
    if not result or not result["rules"]:
        raise HTTPException(409, tr("还没有计算结果，算完才能手动修改", "No results yet; calculate before overriding"))
    allowed = {n for names in LINES[prop.business_line]["overridable"].values() for n in names}
    if unknown := set(body.values) - allowed:
        raise HTTPException(422, tr("这些结果不能手动修改：", "These results cannot be overridden: ") + ", ".join(sorted(unknown)))
    if any(v is not None and v < 0 for v in body.values.values()):
        raise HTTPException(422, tr("手动值不能小于 0", "A manual value cannot be below 0"))
    rule_value = {ln["name"]: ln.get("rule_value", ln["value"]) for r in result["rules"] for ln in r["lines"]}
    overrides = dict(rev.overrides or {})
    for name, value in body.values.items():
        if value is None or value == rule_value.get(name):
            overrides.pop(name, None)
            continue
        if not body.reason.strip():
            raise HTTPException(422, tr("手动修改要写原因", "A manual change needs a reason"))
        overrides[name] = {"value": _num(value), "reason": body.reason.strip(), "by": user.name, "at": iso(utcnow())}
    rev.overrides = overrides or None
    refresh_status(db, prop)
    db.commit()
    return view(db, prop)


@router.put("/{proposal_id}/boq")
def save_boq(proposal_id: int, body: BoqIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """客户版 BOQ：改描述、规格、数量，或手动添加行。改了数量要写原因，标「手动」；数量改回规则值就恢复。"""
    prop = get_proposal(db, proposal_id)
    rev = editable(db, prop, user)
    used, result = compute(db, prop)
    default = client_boq(db, prop, used, result, None)
    if default is None:
        raise HTTPException(409, tr("还没有计算结果，算完才能改 BOQ", "No results yet; calculate before editing the BOQ"))
    rules = {r["key"]: r for r in default["rows"]}
    old = rev.boq_edits or {}
    stamp = {"by": user.name, "at": iso(utcnow())}

    def stamped(out: dict, prev: dict) -> dict:  # 内容没变就保留原来的修改人和时间
        same = prev.get("by") and {k: v for k, v in prev.items() if k not in ("by", "at")} == out
        return out | ({"by": prev["by"], "at": prev["at"]} if same else stamp)

    rows = {}
    for key, e in body.rows.items():
        if key not in rules:
            raise HTTPException(422, tr("BOQ 里没有这一行", "This row is not in the BOQ"))
        r, out = rules[key], {}
        if e.title is not None and e.title.strip() and e.title.strip() != r["title_default"]:
            out["title"] = e.title.strip()
        specs = None if e.specs is None else [x.strip() for x in e.specs if x.strip()]
        if specs is not None and specs != r["specs_default"]:
            out["specs"] = specs
        if e.qty is not None and _num(e.qty) != r["rule_qty"]:
            if not e.reason.strip():
                raise HTTPException(422, tr(f"「{r['title_default']}」改了数量，要写原因",
                                           f"“{r['title_default']}”: a changed quantity needs a reason"))
            out |= {"qty": _num(e.qty), "reason": e.reason.strip()}
        if out:
            rows[key] = stamped(out, (old.get("rows") or {}).get(key, {}))
    prev_added = {a["key"]: a for a in old.get("added") or []}
    added, n = [], max([int(k[1:]) for k in prev_added if k[1:].isdigit()], default=0)
    for a in body.added:
        if a.key not in prev_added:
            n += 1
        key = a.key if a.key in prev_added else f"x{n}"
        out = {"key": key, "title": a.title.strip(), "specs": [x.strip() for x in a.specs if x.strip()],
               "qty": _num(a.qty), "unit": a.unit}
        added.append(stamped(out, prev_added.get(key, {})))
    group = (body.group or "").strip()
    rev.boq_edits = {"group": group if group and group != default["group_default"] else None,
                     "rows": rows, "added": added}
    db.commit()
    return view(db, prop)


@router.get("/{proposal_id}/boq.xlsx")
def export_boq(proposal_id: int, request: Request, rev: int | None = None, user: User | None = Depends(current_user),
               db: Session = Depends(get_db)):
    """导出客户版 BOQ（Excel）。文件属性里写 Rev、规则、产品库、模板版本；没批准的 Rev 标 DRAFT。
    已批准的第一次导出存档，之后给同一份（CR-9 · 07）。"""
    from .review import export_file
    prop = get_proposal(db, proposal_id)
    rev = get_rev(prop, rev)
    used, result = compute(db, prop, rev)
    boq = client_boq(db, prop, used, result, rev.boq_edits)
    if boq is None:
        raise HTTPException(409, tr("还没有计算结果，算完才能导出 BOQ", "No results yet; calculate before exporting the BOQ"))
    project = db.get(Project, prop.project_id)
    stamp = " · ".join(([] if rev.status == "approved" else ["DRAFT"]) + [
        f"Rev {rev.rev_no}", f"Rules {used['rules'].version}", f"Product library {used['library'].version}",
        f"Template {used['template'].version}"])
    meta = {"title": f"Bill of Quantities · {prop.name}",
            "subtitle": " · ".join(x for x in (project.name, project.client, project.project_no) if x), "stamp": stamp}
    name = f"{safe_name(project.name)}_{safe_name(prop.name)}_BOQ_Rev{rev.rev_no}.xlsx"
    return export_file(db, request, prop, rev, "boq", "en", lambda: to_xlsx(boq, meta), user, name,
                       "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


# ---- 拼接与线路图（CR-3） ----

class DrawingIn(BaseModel):
    power: dict[str, int] = {}
    data: dict[str, int] = {}


@router.put("/{proposal_id}/drawing")
def save_drawing(proposal_id: int, body: DrawingIn, user: User = Depends(require_user), db: Session = Depends(get_db)):
    """手动调整回路 / 网线分组（随 Rev 保存）；空的 = 恢复自动。改完立即重新校验，超载的标红、不能批准。"""
    prop = get_proposal(db, proposal_id)
    rev = editable(db, prop, user)
    used, result = compute(db, prop)
    auto = drawing_of(used, result, None)
    if auto is None:
        raise HTTPException(409, tr("还没有计算结果，算完才能调整图纸", "No results yet; calculate before adjusting the drawing"))
    ids = {c["id"]: c for c in auto["cabinets"]}
    faces = {p["id"]: p for p in auto.get("panels") or []}  # 多面屏：只能换到同一面的编号里
    for kind, key in (("power", "circuits"), ("data", "cables")):
        for cid, no in getattr(body, kind).items():
            lo, hi = faces[ids[cid]["face"]][key] if faces and cid in ids else (1, len(auto[key]))
            if cid not in ids or not lo <= no <= hi:
                raise HTTPException(422, tr(f"没有箱体 {cid}，或编号超出 {lo}–{hi}", f"No cabinet {cid}, or number outside {lo}–{hi}"))
    rev.drawing_edits = {  # 和自动结果一样的不存
        "power": {k: v for k, v in body.power.items() if v != ids[k]["circuit"]},
        "data": {k: v for k, v in body.data.items() if v != ids[k]["cable"]},
    }
    db.commit()
    return view(db, prop)


def _drawing_export(db: Session, proposal_id: int, lang: str, rev_no: int | None = None):
    """导出按导出时选的语言（CR-4），图上的校验、计算依据也用这个语言。"""
    prop = get_proposal(db, proposal_id)
    rev = get_rev(prop, rev_no)
    with use(lang):
        used, result = compute(db, prop, rev)
        d = drawing_of(used, result, rev.drawing_edits)
        if d is None:
            raise HTTPException(409, tr("还没有计算结果，算完才能导出图纸", "No results yet; calculate before exporting the drawing"))
        project = db.get(Project, prop.project_id)
        draft = rev.status != "approved"
        stamp = " · ".join([f"Rev {rev.rev_no}", tr("规则 ", "Rules ") + used["rules"].version,
                            tr("产品库 ", "Product library ") + used["library"].version] + (["DRAFT"] if draft else []))
    meta = {"project": f"{project.name} · {prop.name}", "stamp": stamp, "draft": draft, "values": result["values"]}
    base = f"{safe_name(prop.name)}_{{kind}}_Rev{rev.rev_no}{'_DRAFT' if draft else ''}"
    return d, meta, base


def _file(data: bytes | str, name: str, media: str) -> Response:
    """下载文件名：filename* 带中文，filename 给不认 filename* 的浏览器一个纯 ASCII 的名字。"""
    ascii_name = name.encode("ascii", "ignore").decode().replace('"', "") or "download"
    return Response(data, media_type=media, headers={
        "Content-Disposition": f"attachment; filename=\"{ascii_name}\"; filename*=UTF-8''{quote(name)}"})


Lang = Literal["zh", "en"]


@router.get("/{proposal_id}/drawing.svg")
def export_drawing_svg(proposal_id: int, lang: Lang = "zh", rev: int | None = None, layers: str | None = None, db: Session = Depends(get_db)):
    d, meta, base = _drawing_export(db, proposal_id, lang, rev)
    shown = None if layers is None else [x for x in layers.split(",") if x in drawing_export.LAYERS]
    return _file(drawing_export.svg(d, meta, lang, shown), base.format(kind="Drawing") + ".svg", "image/svg+xml")


@router.get("/{proposal_id}/wiring.svg")
def export_wiring_svg(proposal_id: int, lang: Lang = "zh", rev: int | None = None, db: Session = Depends(get_db)):
    """方案配置页的接线示意图（CR-11），和图纸、DXF、BOQ 用同一份 W1 结果。"""
    d, _, base = _drawing_export(db, proposal_id, lang, rev)
    return _file(drawing_export.wiring_svg(d, lang), base.format(kind="Wiring") + ".svg", "image/svg+xml")


@router.get("/{proposal_id}/projection/{kind}.svg")
def export_projection_svg(proposal_id: int, kind: Literal[pj_drawings.KINDS], lang: Lang = "zh", rev: int | None = None,
                          db: Session = Depends(get_db)):
    """投影专属图（第 8 步）：elevation 立面融合区、plan 平面机位、section 剖面遮挡。"""
    prop = get_proposal(db, proposal_id)
    r = get_rev(prop, rev)
    with use(lang):
        used, result = compute(db, prop, r)
        d = projection_of(prop, used, result, r)
        if d is None:
            raise HTTPException(409, tr("没有投影专属图：先算出投影的结果", "No projection drawings: calculate the projection first"))
        stamp = " · ".join([f"Rev {r.rev_no}", tr("规则 ", "Rules ") + used["rules"].version]
                           + ([] if r.status == "approved" else ["DRAFT"]))
        body = pj_drawings.svg(kind, d, stamp)
    name = f"{safe_name(prop.name)}_{kind.capitalize()}_Rev{r.rev_no}{'' if r.status == 'approved' else '_DRAFT'}.svg"
    return _file(body, name, "image/svg+xml")


@router.get("/{proposal_id}/drawing.dxf")
def export_drawing_dxf(proposal_id: int, request: Request, lang: Lang = "zh", rev: int | None = None,
                       user: User | None = Depends(current_user), db: Session = Depends(get_db)):
    """拼接与线路图 DXF。已批准的第一次导出存档，之后给同一份（CR-9 · 07）。"""
    from .review import export_file
    d, meta, base = _drawing_export(db, proposal_id, lang, rev)
    prop = get_proposal(db, proposal_id)
    return export_file(db, request, prop, get_rev(prop, rev), "dxf", lang,
                       lambda: drawing_export.dxf(d, meta, lang), user,
                       base.format(kind="Drawing") + ".dxf", "application/dxf")


@router.get("/{proposal_id}/drawing.dwg")
def export_drawing_dwg(proposal_id: int, request: Request, lang: Lang = "zh", rev: int | None = None, db: Session = Depends(get_db)):
    oda = request.app.state.oda
    if not drawing_export.oda_available(oda):
        raise HTTPException(409, tr("服务器没有装 ODA File Converter，只能导出 DXF；装 ODA 后可导出 DWG",
                                   "ODA File Converter is not installed on the server; DXF only. Install ODA to export DWG"))
    d, meta, base = _drawing_export(db, proposal_id, lang, rev)
    return _file(drawing_export.dwg(drawing_export.dxf(d, meta, lang), oda), base.format(kind="Drawing") + ".dwg",
                 "application/acad")


@router.get("/{proposal_id}/cabinets.xlsx")
def export_cabinets(proposal_id: int, lang: Lang = "zh", rev: int | None = None, db: Session = Depends(get_db)):
    d, meta, base = _drawing_export(db, proposal_id, lang, rev)
    return _file(drawing_export.cabinets_xlsx(d, meta, lang), base.format(kind="Cabinets").replace("_DRAFT", "") + ".xlsx",
                 "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")


@router.get("/{proposal_id}/drawing.pdf")
def export_drawing_pdf(proposal_id: int, lang: Lang = "zh", rev: int | None = None, db: Session = Depends(get_db)):
    d, meta, base = _drawing_export(db, proposal_id, lang, rev)
    kind = "技术方案" if lang == "zh" else "Technical"
    return _file(drawing_export.pdf(d, meta, d["basis"], lang), base.format(kind=kind) + ".pdf", "application/pdf")
