"""模板：客户版 BOQ 的默认行、方案书的固定条款和纸张（第 8 步）。每次保存整份另存新版本。

行里的 {名字} 换成规则结果或输入；数量要么是固定数（例如 1 lot），要么直接取某个规则结果，模板不自己算数量。
when（可选）：写一个规则结果的名字，它为 0 时这一行不出现（例如用了处理器含发送，就没有单独的控制器行）。
"""
import json
import re
from pathlib import Path

from ..i18n import tr

UNITS = ["sqm", "set", "lot", "pcs"]
NAME = re.compile(r"\{(\w+)\}")
CONTEXT = {"proposal_name", "project_name",  # 除了规则里的名字，模板还能用方案名、项目名
           # CR-18：辅材型号（产品库有就是「 · 品牌 型号」，没有就空）
           "power_cable_product", "data_cable_product", "db_product", "media_pc_product", "structure_product"}
# 条款（第 8 步）：always 始终加入；missing_drawings 资料齐全度不是 A 级时加入（投影）；也可以写某个规则结果的名字，有值时加入
CLAUSE_WHEN = {"always", "missing_drawings"}
CLAUSE_CONTEXT = {"missing_drawings", "affected_items"}  # 资料齐全度条款里自动填的：缺哪些图、哪些数按手填算
PAGES = ["A4", "A3L"]  # 方案书纸张：A4 竖向、A3 横向（投影专属图较宽）


class TemplateError(ValueError):
    pass


def has_seed(line: str) -> bool:
    return (Path(__file__).parent / f"seed_{line.lower()}.json").exists()


def load_seed(line: str) -> dict:
    return json.loads((Path(__file__).parent / f"seed_{line.lower()}.json").read_text(encoding="utf-8"))


def _text(where: str, value, known: set[str], required=False) -> None:
    if not isinstance(value, str) or len(value) > 300 or (required and not value.strip()):
        raise TemplateError(where + tr("：要填文字（最多 300 字）", ": text required (up to 300 characters)"))
    if "{" in NAME.sub("", value) or "}" in NAME.sub("", value):
        raise TemplateError(where + tr("：花括号只能用来写 {名字}", ": braces are only for {name}"))
    if unknown := sorted(set(NAME.findall(value)) - known):
        raise TemplateError(where + tr("：不认识 ", ": unknown ") + ", ".join("{" + u + "}" for u in unknown))


def validate(content: dict, line: str, known: set[str]) -> None:
    """known：规则集里的输入和结果名字。"""
    if content.get("business_line") != line:
        raise TemplateError(tr("业务线不对", "Wrong business line"))
    known = known | CONTEXT
    boq = content["boq"]
    _text(tr("组标题", "Group title"), boq["group"], known, required=True)
    rows, keys = boq["rows"], set()
    if not isinstance(rows, list) or not rows:
        raise TemplateError(tr("至少要有一行", "At least one row is required"))
    for i, r in enumerate(rows, 1):
        where = tr(f"第 {i} 行", f"Row {i}")
        if not isinstance(r.get("key"), str) or not re.fullmatch(r"[a-z0-9_]{1,40}", r["key"]) or r["key"] in keys:
            raise TemplateError(where + tr("：编号要用小写字母、数字、下划线，且不能重复",
                                             ": key must be lowercase letters, digits or underscores, and unique"))
        keys.add(r["key"])
        _text(where + tr(" 描述", " description"), r["title"], known, required=True)
        if not isinstance(r["specs"], list) or len(r["specs"]) > 12:
            raise TemplateError(where + tr("：规格最多 12 行", ": up to 12 spec lines"))
        for j, spec in enumerate(r["specs"], 1):
            _text(where + tr(f" 规格 {j}", f" spec {j}"), spec, known, required=True)
        for k in ("note", "source"):
            if k in r:
                _text(where + (tr(" 备注", " note") if k == "note" else tr(" 来源", " source")), r[k], known)
        if "when" in r and r["when"] not in known:
            raise TemplateError(where + tr("：「出现条件」要填某个规则结果的名字", ": “show when” must be a rule result name"))
        if r["unit"] not in UNITS:
            raise TemplateError(where + tr("：单位只能是 ", ": unit must be ") + " / ".join(UNITS))
        qty = r["qty"]
        if isinstance(qty, bool) or not (isinstance(qty, str) and qty in known
                                          or isinstance(qty, (int, float)) and qty >= 0):
            raise TemplateError(where + tr("：数量要填一个不小于 0 的数，或某个规则结果的名字",
                                             ": quantity must be a number ≥ 0 or a rule result name"))
    if content.get("page", "A4") not in PAGES:
        raise TemplateError(tr("纸张只能是 ", "Page must be ") + " / ".join(PAGES))
    keys = set()
    for i, c in enumerate(content.get("clauses") or [], 1):
        where = tr(f"第 {i} 条条款", f"Clause {i}")
        if not isinstance(c.get("key"), str) or not re.fullmatch(r"[a-z0-9_]{1,40}", c["key"]) or c["key"] in keys:
            raise TemplateError(where + tr("：编号要用小写字母、数字、下划线，且不能重复",
                                             ": key must be lowercase letters, digits or underscores, and unique"))
        keys.add(c["key"])
        for lang in ("zh", "en"):
            _text(where + (tr("（中文）", " (Chinese)") if lang == "zh" else tr("（英文）", " (English)")), c.get(lang),
                  known | CLAUSE_CONTEXT, required=True)
        if c.get("when") not in CLAUSE_WHEN | known:
            raise TemplateError(where + tr("：「加入条件」要填 always、missing_drawings 或某个规则结果的名字",
                                             ": “added when” must be always, missing_drawings or a rule result name"))
