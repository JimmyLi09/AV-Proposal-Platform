"""产品库「待补」看板（开发清单 F4，2026-12-01，先做 LED）。

列出在用（首选 / 已批准）的产品缺了什么：缺了就算不了、或只能估算 / 写待确定。只看、不改；点一行到那个产品去补。
"""
from .. import lines
from ..i18n import tr

# (字段, 中文, English, 缺了会怎样)
NEED = {
    "cabinet": [
        ("pixel_pitch_mm", "点间距", "pixel pitch", "block"),
        ("module_w_mm", "模组宽", "module width", "block"),
        ("module_h_mm", "模组高", "module height", "block"),
        ("cabinet_sizes_mm", "箱体尺寸", "cabinet sizes", "block"),
        ("cabinet_max", "每箱最大电流 / 功率", "max current / power per cabinet", "estimate"),
        ("brightness_nits", "亮度", "brightness", "check"),
    ],
    "controller": [("capacity_px", "带载像素", "pixel capacity", "block"), ("ports", "网口数", "ports", "block")],
    "processor": [("max_px", "带载像素", "pixel capacity", "block"), ("inputs", "输入路数", "inputs", "block")],
}
MISSING_ACCESSORIES = [("cable", "power", "电源线", "Power cable"), ("cable", "data", "网线", "Data cable"),
                       ("power_dist", None, "配电箱 / 空开", "Distribution board / MCB"),
                       ("media", "pc", "播控电脑", "Media PC"), ("mount", "steel", "钢结构", "Steel frame")]
EFFECT = {"block": ("算不了", "cannot calculate"), "estimate": ("按面积估算（示例值）", "estimated from area (sample)"),
          "check": ("F15 亮度检查写待确定", "F15 brightness check is to be confirmed")}


def _empty(v) -> bool:
    return v in (None, "", [], {})


def gaps(line: str, products: list[dict]) -> list[dict]:
    if not lines.get(line).has(lines.PRODUCT_GAPS):
        return []
    out = []
    for p in products:
        if p.get("status") == "retired":
            continue
        items = []
        for field, zh, en, effect in NEED.get(p.get("category"), []):
            if _empty(p.get(field)):
                ez, ee = EFFECT[effect]
                items.append({"field": field, "effect": effect, "text": tr(f"缺{zh} → {ez}", f"No {en} → {ee}")})
        b = p.get("brightness_nits")
        if p.get("category") == "cabinet" and not _empty(b) and not 100 <= float(b) <= 20000:
            items.append({"field": "brightness_nits", "effect": "check",
                          "text": tr(f"亮度 {b} 不像亮度（常见 100–20000），可能读错", f"Brightness {b} looks wrong (usually 100–20000)")})
        if p.get("sample"):
            items.append({"field": "sample", "effect": "estimate",
                          "text": tr("示例产品还在用" + ("（首选，会被优先推荐）" if p.get("status") == "preferred" else ""),
                                     "Sample product still in use" + (" (preferred, recommended first)" if p.get("status") == "preferred" else ""))})
        if _empty(p.get("datasheet")):
            items.append({"field": "datasheet", "effect": "info", "text": tr("没有规格书", "No datasheet")})
        if items:
            out.append({"id": p["id"], "model": p.get("model") or p["id"], "category": p.get("category"), "items": items})
    # CR-18：常用辅材还没入库 → BOQ 照旧，只是不写型号（不阻断）
    live = [p for p in products if p.get("status") != "retired"]
    for cat, kind, zh, en in MISSING_ACCESSORIES:
        if not any(p.get("category") == cat and (kind is None or p.get("kind") == kind) for p in live):
            out.append({"id": f"+{cat}:{kind or ''}", "model": tr(zh, en), "category": cat, "missing": True,
                        "items": [{"field": "", "effect": "info",
                                   "text": tr("还没有入库 → BOQ 不写型号（数量照算）", "Not in the library yet → the BOQ names no model (quantities unchanged)")}]})
    order = {"block": 0, "check": 1, "estimate": 2, "info": 3}
    return sorted(out, key=lambda g: min(order[i["effect"]] for i in g["items"]))
