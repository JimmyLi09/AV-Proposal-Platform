"""CR-18：BOQ 模板里写辅材型号的位置。种子模板直接写好；已有的模板由迁移 0026 另存一个新版本（旧版本不变）。"""

# (原写法, 加上型号后的写法)；产品库里没有这类辅材时名字是空的，BOQ 和原来一样
REPLACE = [
    ("DB box with {mcb_a} A single-phase MCB × {circuits} circuits",
     "DB box{db_product} with {mcb_a} A single-phase MCB × {circuits} circuits"),
    ("3-core {power_cable_mm2} mm² power cable × ", "3-core {power_cable_mm2} mm² power cable{power_cable_product} × "),
    ("CAT6 data cable × ", "CAT6 data cable{data_cable_product} × "),
    ("Server PC set (includes", "Server PC set{media_pc_product} (includes"),
    ("Supply and install metal frame structure (", "Supply and install metal frame structure{structure_product} ("),
]


def apply(content: dict) -> dict | None:
    """改好的模板内容；没有要改的（已经改过、或写法被人改过）返回 None。"""
    changed = False

    def fix(s: str) -> str:
        nonlocal changed
        for old, new in REPLACE:
            if old in s and new not in s:
                s, changed = s.replace(old, new), True
        return s
    rows = [r | {"title": fix(r["title"]), "specs": [fix(x) for x in r["specs"]]} for r in content["boq"]["rows"]]
    return content | {"boq": content["boq"] | {"rows": rows}} if changed else None
