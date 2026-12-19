"""业务线注册表（CR-21）。

平台是多业务综合平台：01 → 07 的流程、Rev 锁定、账号、项目编号所有业务线共用；
每条业务线只在这里注册一次，流程代码按注册的属性走，不再写死「如果是 LED / 投影」。

一条业务线要注册 6 样（见 docs/CR-2026-12-18）：01 / 02–04 字段、规则包、产品分类、图纸、模板、资料库分区。
字段、规则、产品、模板的内容在各自的库里按业务线代码存（界面可改、带版本）；这里只放流程要用的元数据：
- family：界面和图纸的大类。同一大类的业务线共用界面（例如以后的电视拼接墙可以和 LED 同为 screen）。
- dims：宽、高两个输入字段名（相似案例、读图样本、资料库对照都用它）。
- features：这条业务线打开的流程功能。
"""
from dataclasses import dataclass, field

from .i18n import tr

# features 可用的值
LOAD_BUDGET = "load_budget"            # 05 带载预算（回路 / 网口）
SANITY = "sanity"                      # 超出常见范围的输入提醒
RULES_UPGRADE_NOTE = "rules_upgrade_note"  # 05 升级提示里写「新规则改了什么」
WIRING_DRAWING = "wiring_drawing"      # 拼接与线路图（CR-3），多面时一张展开总图
BOQ_PER_FACE = "boq_per_face"          # 多面时 BOQ 每面一组
PROJECTION_DRAWINGS = "projection_drawings"  # 立面融合区、平面机位、剖面（第 8 步）
COMPLETENESS = "completeness"          # 资料齐全度（A / B / C 级）
PRODUCT_GAPS = "product_gaps"          # 产品库「待补」看板


@dataclass(frozen=True)
class Line:
    code: str
    name: tuple[str, str]
    multi_name: tuple[str, str]
    family: str
    noun: tuple[str, str]  # 句子里怎么称呼（方案概述：「多面 LED 屏，共 3 面」）
    dims: tuple[str, str]
    features: frozenset = field(default_factory=frozenset)
    field_alias: dict = field(default_factory=dict)  # 通用字段名 → 本业务线字段名（读文件时用）
    form_file: str = ""

    def label(self, multi: bool = False) -> str:
        return tr(*(self.multi_name if multi else self.name))

    def has(self, feature: str) -> bool:
        return feature in self.features

    def out(self) -> dict:
        return {"code": self.code, "name": tr(*self.name), "multi_name": tr(*self.multi_name), "family": self.family,
                "dims": list(self.dims), "features": sorted(self.features)}


_REGISTRY: dict[str, Line] = {}


def register(line: Line) -> Line:
    _REGISTRY[line.code] = line
    return line


def unregister(code: str) -> None:  # 测试用
    _REGISTRY.pop(code, None)


def get(code: str) -> Line:
    if code not in _REGISTRY:
        raise KeyError(f"unknown business line: {code}")
    return _REGISTRY[code]


def codes() -> list[str]:
    return list(_REGISTRY)


def valid(code: str | None) -> bool:
    return code in _REGISTRY


def configured() -> list[str]:
    """已经有规则包的业务线（新业务线注册了、还没准备规则时不出现在资料库对照这些地方）。"""
    from .rules.engine import LINES as ENGINES
    return [c for c in _REGISTRY if c in ENGINES]


def first() -> str:
    return next(iter(_REGISTRY))


register(Line(
    code="LED", name=("LED", "LED"), multi_name=("多面 LED", "Multi-face LED"), family="screen", noun=("LED 屏", "LED screen"),
    dims=("width_mm", "height_mm"),
    features=frozenset({LOAD_BUDGET, SANITY, RULES_UPGRADE_NOTE, WIRING_DRAWING, BOQ_PER_FACE, PRODUCT_GAPS}),
    form_file="requirement-form-LED.xlsx",
))
register(Line(
    code="PJ", name=("投影", "Projection"), multi_name=("多面投影", "Multi-face projection"), family="projection", noun=("投影", "projection"),
    dims=("wall_width_mm", "wall_height_mm"),
    features=frozenset({PROJECTION_DRAWINGS, COMPLETENESS}),
    field_alias={"width_mm": "wall_width_mm", "height_mm": "wall_height_mm"},
    form_file="requirement-form-projection.xlsx",
))
