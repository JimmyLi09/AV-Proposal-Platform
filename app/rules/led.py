"""LED 业务线：尺寸吸附，以及步骤类规则（步骤写在代码里，只改参数）。"""
import math
import re
from decimal import ROUND_CEILING, Decimal

from ..i18n import text, tr
from ..products.library import active, load_reference, name
from . import wiring
from .expr import fmt


def _n(x: Decimal) -> str:
    return str(int(x)) if x == x.to_integral_value() else str(x.normalize())


def size_choices(ctx: dict) -> dict:
    """尺寸不是模组整数倍时，给出两个最近的有效尺寸让人选，不报错。"""
    choices = {}
    for dim, module in (("width_mm", "module_w_mm"), ("height_mm", "module_h_mm")):
        if dim in ctx and module in ctx and ctx[dim] % ctx[module]:
            low = ctx[dim] // ctx[module] * ctx[module]
            # 比一块模组还小（例：屏宽填成米 13.5）：只给一块模组，不给 0
            choices[dim] = [low, low + ctx[module]] if low > 0 else [ctx[module]]
    return choices


# 2026-12-01 Jimmy「不对的地方要 highlight」：常见填错（单位填错、少一个 0）的提醒范围。只提醒、不挡计算；
# 是检查数据用的经验范围，不参与计算（计算用的系数都在规则集里）。
TYPICAL = {
    "pixel_pitch_mm": (0.5, 20, ("点间距一般 0.5–20 mm", "Pixel pitch is usually 0.5–20 mm")),
    "width_mm": (300, 100000, ("屏宽按毫米填（例 4480），像是填成了米或多了位数", "Width is in mm (e.g. 4480); looks like metres or extra digits")),
    "height_mm": (300, 100000, ("屏高按毫米填（例 2560），像是填成了米或多了位数", "Height is in mm (e.g. 2560); looks like metres or extra digits")),
    "viewing_distance_m": (0.3, 100, ("观看距离按米填（例 4-6），像是填成了毫米", "Viewing distance is in metres (e.g. 4-6); looks like mm")),
    "brightness_required_nits": (100, 10000, ("亮度一般室内 600–800、户外 5000 以上，请核对", "Brightness is usually 600–800 indoor, 5000+ outdoor; please check")),
    "signal_sources": (1, 64, ("信号源数量一般 1–64", "Signal sources are usually 1–64")),
}


def sanity(inputs: dict) -> list[dict]:
    """超出常见范围的输入：[{field, value, text}]；多面屏每一面的宽、高也查（field 写成 A.width_mm）。"""
    out = []

    def check(field, key, value):
        lo, hi, (zh, en) = TYPICAL[key]
        values = value if isinstance(value, (list, tuple)) else [value]
        try:
            nums = [float(x) for x in values if x not in (None, "")]
        except (TypeError, ValueError):
            return
        if any(x < lo or x > hi for x in nums):
            out.append({"field": field, "value": value, "text": tr(zh, en)})

    for key in TYPICAL:
        if inputs.get(key) not in (None, ""):
            check(key, key, inputs[key])
    for f in inputs.get("faces") or []:
        for key in ("width_mm", "height_mm"):
            if f.get(key) not in (None, ""):
                check(f"{f['id']}.{key}", key, f[key])
    return out


def parse_sizes(text) -> list[list[Decimal]]:
    """规则参数「可组合箱体尺寸」：'640x480, 640x640, 320x480'（x / × / * 都行）→ [[640, 480], ...]。"""
    out = []
    for part in re.split(r"[,，;；\s]+", str(text or "")):
        if m := re.fullmatch(r"(\d+(?:\.\d+)?)\s*[x×X*]\s*(\d+(?:\.\d+)?)", part):
            out.append([Decimal(m[1]), Decimal(m[2])])
    return out


def family(ctx: dict) -> tuple[list, set]:
    """这个箱体能用的尺寸：产品库登记的在前（第一个是主尺寸），再加规则集里的公司标准尺寸
    （2026-11-30 Jimmy：640×480、640×640、320×480、320×640 等可自由组合；模组整除的才加）。返回（尺寸, 加上去的）。"""
    sizes = [[Decimal(str(w)), Decimal(str(h))] for w, h in ctx.get("cabinet_sizes_mm") or []]
    mw, mh = ctx.get("module_w_mm"), ctx.get("module_h_mm")
    added = set()
    for w, h in parse_sizes(ctx.get("standard_cabinet_sizes")):
        if [w, h] in sizes or not mw or not mh or w % Decimal(str(mw)) or h % Decimal(str(mh)):
            continue
        sizes.append([w, h])
        added.add((w, h))
    return sizes, added


def _order(values: list) -> list:
    """去重，第一个（主尺寸）在前，其余从大到小。"""
    first, rest = values[0], sorted(set(values) - {values[0]}, reverse=True)
    return [first, *rest]


def grid(width: Decimal, height: Decimal, sizes: list) -> tuple[list, list] | None:
    """宽按箱体宽组合成列、高按箱体高组合成行，主尺寸优先；每种用到的「列宽 × 行高」都要是能用的尺寸。
    返回（[[列宽, 列数]...], [[行高, 行数]...]），拼不出返回 None。"""
    if not sizes or width <= 0 or height <= 0:
        return None
    widths = _order([w for w, _ in sizes])
    cols = _stack(width, widths)
    if cols is None:
        return None
    used_w = [w for w, n in zip(widths, cols) if n]
    have = {(w, h) for w, h in sizes}
    heights = [h for h in _order([h for _, h in sizes]) if all((w, h) in have for w in used_w)]
    rows = _stack(height, heights)
    if rows is None:
        return None
    return ([[w, n] for w, n in zip(widths, cols) if n], [[h, n] for h, n in zip(heights, rows) if n])


def cabinet_choices(ctx: dict) -> dict:
    """2026-11-21：模组整除、但现有箱体拼不出（例：COB 600×337.5，屏高 1856.25 = 5.5 箱；F3 会阻断）时，
    给箱体拼得出的两个最近尺寸（单屏用；多面屏照旧按面阻断）。2026-11-30：宽、高都可以用不同尺寸组合。"""
    sizes, _ = family(ctx)
    if not sizes:
        return {}
    widths = _order([w for w, _ in sizes])
    fits = {"width_mm": lambda x: _stack(x, widths) is not None,
            "height_mm": lambda x: grid(widths[0], x, sizes) is not None}
    choices = {}
    for dim, module in (("width_mm", "module_w_mm"), ("height_mm", "module_h_mm")):
        if dim not in ctx or module not in ctx or fits[dim](ctx[dim]):
            continue
        step, target = ctx[module], ctx[dim]
        reach = int(max([w for w, _ in sizes] + [h for _, h in sizes]) // step) + 1
        low = next((target - k * step for k in range(1, reach + 1) if target - k * step > 0 and fits[dim](target - k * step)), None)
        high = next((target + k * step for k in range(1, reach + 1) if fits[dim](target + k * step)), None)
        if opts := [x for x in (low, high) if x is not None]:
            choices[dim] = opts
    return choices


def apply_defaults(inputs: dict, params: dict, library: dict | None = None) -> tuple[dict, dict]:
    """2026-11-21 只有图片的项目：资料没写的使用环境、安装、维护、亮度、观看距离、信号源先按缺省值算（待确定）。
    缺省值是规则集参数（default_*，界面可改、带版本）；老版本规则集没有这些参数就不补。尺寸和点间距不补。"""
    out, assumed = dict(inputs), {}

    def put(name, value):
        if value is not None and out.get(name) in (None, "", []):
            out[name] = assumed[name] = value

    put("environment", params.get("default_environment"))
    put("installation", params.get("default_installation"))
    put("maintenance", params.get("default_maintenance"))
    put("brightness_required_nits", params.get(f"default_brightness_{out.get('environment')}"))
    # 2026-12-05 Jimmy：信号源正常就按 1 路算——照样补上，但不算「待确定」
    if out.get("signal_sources") in (None, "", []) and params.get("default_signal_sources") is not None:
        out["signal_sources"] = params["default_signal_sources"]
    if library and out.get("pixel_pitch_mm") in (None, "") and "default_environment" in params:
        put("pixel_pitch_mm", _pitch_for(out, params, library))
    pitch, per_mm, factor = out.get("pixel_pitch_mm"), params.get("viewing_m_per_mm"), params.get("default_viewing_max_factor")
    if pitch and per_mm and factor:
        near = round(float(pitch) * float(per_mm), 2)
        put("viewing_distance_m", [near, round(near * float(factor), 2)])
    return out, assumed


def _pitch_for(inputs: dict, params: dict, library: dict):
    """点间距没写（例：只有现场照片）：从产品库里挑。写了观看距离时，点间距不超过「最近观看距离 ÷ 每毫米观看距离」，
    取满足的最大点间距（首选在前）；没写观看距离就取首选箱体。只在使用环境、维护方式对得上的箱体里挑。"""
    fits = [p for p in active(library, "cabinet") if p.get("pixel_pitch_mm") and inputs.get("environment") in p["scenes"]
            and p["maintenance"] in (inputs.get("maintenance"), "both")]
    view, per_mm = inputs.get("viewing_distance_m"), params.get("viewing_m_per_mm")
    if view and per_mm:
        limit = float(view[0]) / float(per_mm)
        fits = [p for p in fits if float(p["pixel_pitch_mm"]) <= limit + 1e-9]
        fits.sort(key=lambda p: (-float(p["pixel_pitch_mm"]), p["status"] != "preferred"))
    else:
        fits.sort(key=lambda p: p["status"] != "preferred")
    return fits[0]["pixel_pitch_mm"] if fits else None


def auto_pick(value, options: list):
    """系统先替人选一个（待确定）：离设计尺寸最近的；一样近取小的，不超出设计尺寸。"""
    return min(options, key=lambda x: (abs(x - value), x))


def _stack(height: Decimal, heights: list) -> list | None:
    """每列从上到下怎么叠：尽量多用排在前面的尺寸（主尺寸优先），拼不出返回 None。"""
    if not heights:
        return [] if height == 0 else None
    h, rest = heights[0], heights[1:]
    for count in range(int(height // h), -1, -1):
        tail = _stack(height - count * h, rest)
        if tail is not None:
            return [count, *tail]
    return None


def cabinet_layout(ctx: dict, catalog: dict) -> dict:
    """F3：屏宽按箱体宽组合成列、屏高按箱体高组合成行，主尺寸（产品库第一个）优先；
    2026-11-30：宽、高都可以混用不同尺寸，产品库没登记的公司标准尺寸也能用（写「待确定」）。"""
    sizes, added = family(ctx)
    layout = grid(ctx["width_mm"], ctx["height_mm"], sizes)
    if layout is None:
        widths = _order([w for w, _ in sizes])
        names = tr("、", ", ").join(f"{_n(w)}×{_n(h)}" for w, h in sizes)
        if _stack(ctx["width_mm"], widths) is None:
            return {"check": "BLOCK", "focus": ["width_mm"],
                    "note": tr(f"屏宽 {_n(ctx['width_mm'])} 用现有箱体宽拼不出（可用：{names}）",
                               f"Width {_n(ctx['width_mm'])} cannot be made from the cabinet widths ({names})")}
        return {"check": "BLOCK", "focus": ["height_mm"],
                "note": tr(f"屏高 {_n(ctx['height_mm'])} 用现有箱体高拼不出（可用：{names}）",
                           f"Height {_n(ctx['height_mm'])} cannot be made from the cabinet heights ({names})")}
    cols, rows = layout
    ncols = sum(n for _, n in cols)
    used = [(w, h, Decimal(cn * rn)) for w, cn in cols for h, rn in rows]
    total = sum(n for _, _, n in used)
    outputs = {
        "cabinets": Decimal(total),
        "layout": " + ".join(f"{_n(n)} x {_n(w)}x{_n(h)}" for w, h, n in used),
        "cabinet_counts": [[w, h, Decimal(n)] for w, h, n in used],
        "grid_cols": [[w, Decimal(n)] for w, n in cols],
        "grid_rows": [[h, Decimal(n)] for h, n in rows],
    }
    trace = ("cols " + " + ".join(f"{n} × {_n(w)}" for w, n in cols) + " · rows " + " + ".join(f"{n} × {_n(h)}" for h, n in rows)
             + " → " + " + ".join(_n(n) for _, _, n in used))
    extra = [f"{_n(w)}×{_n(h)}" for w, h, _ in used if (w, h) in added]
    if extra:
        trace += tr(f" · {('、'.join(extra))} 是公司标准尺寸、产品库没登记，待确定",
                    f" · {', '.join(extra)}: company standard size not listed for this cabinet, to be confirmed")
    # CR-10：每种箱体尺寸的最大功率 / 电流（产品库）。F5 用 Σ 箱数 × 最大功率，F6 用最大的单箱电流
    ratings = (catalog.get("cabinet") or {}).get("max") or {}
    rated = [(Decimal(n), ratings.get(wiring.size_key(w, h)) or {}) for w, h, n in used]
    outputs["cabinets_w"] = (sum((n * Decimal(str(r["w"])) for n, r in rated), Decimal(0))
                             if all(r.get("w") for _, r in rated) else Decimal(0))
    estimated = False
    if all(r.get("a") for _, r in rated):
        outputs["cabinet_max_a"] = max(Decimal(str(r["a"])) for _, r in rated)
        trace += f" · Σ {_n(outputs['cabinets_w'])} W · max {_n(outputs['cabinet_max_a'])} A"
    elif (wpm2 := ctx.get(f"w_per_m2_{ctx.get('environment')}")) and ctx.get("mains_v"):
        # 2026-11-21：产品库没填每箱最大电流时先估算接着算（待确定）：最大那种箱体的面积 × 每平米功耗 ÷ 电压
        biggest = max(w * h for w, h, _ in used)
        outputs["cabinet_max_a"] = (biggest / Decimal(1_000_000) * wpm2 / ctx["mains_v"]).quantize(Decimal("0.01"))
        trace += tr(f" · 估算单箱电流 {_n(outputs['cabinet_max_a'])} A（产品库没有每箱最大电流：箱体面积 × {_n(wpm2)} W/㎡ ÷ "
                    f"{_n(ctx['mains_v'])} V，待确定）",
                    f" · estimated cabinet current {_n(outputs['cabinet_max_a'])} A (no max current in the library: cabinet area × "
                    f"{_n(wpm2)} W/m² ÷ {_n(ctx['mains_v'])} V, to be confirmed)")
        estimated = True
    return {"outputs": outputs, "trace": trace, "sample": estimated or bool(extra) or any(r.get("sample") for _, r in rated)}


ROUTES = {"S": lambda: tr("S 形", "S path"), "straight": lambda: tr("直走", "straight")}
GROUPING = {"rows": lambda: tr("按行整行", "whole rows"), "count": lambda: tr("按箱数", "by cabinet count")}


def wiring_layout(ctx: dict, catalog: dict) -> dict:
    """W1 接线布置（CR-10 / CR-11）：电源按 F6 回路数连续平均分组，网线按行整行或按箱数装；逐组检查带载。"""
    ratings = (catalog.get("cabinet") or {}).get("max") or {}
    p = wiring.plan(ctx["width_mm"], ctx["cabinet_counts"], ctx["pixel_pitch_mm"], ratings, ctx["circuits"], ctx)
    usable, chain, cap = ctx["usable_a"], ctx["chain_max"], ctx["px_per_data_cable"]
    problems = []
    for g in p["power"]:
        if g["over_a"]:
            problems.append(tr(f"回路 {g['no']} 电流 {_n(g['amps'])} A > 可用 {_n(usable)} A",
                               f"Circuit {g['no']}: {_n(g['amps'])} A > usable {_n(usable)} A"))
        if g["over_chain"]:
            problems.append(tr(f"回路 {g['no']} 串接 {len(g['cabinets'])} 箱 > 上限 {_n(chain)}",
                               f"Circuit {g['no']}: {len(g['cabinets'])} cabinets in a chain > limit {_n(chain)}"))
    for g in p["data"]:
        if g["over"]:
            problems.append(tr(f"网口 {g['no']} {fmt(g['px'])} px > {fmt(cap)} px",
                               f"Port {g['no']}: {fmt(g['px'])} px > {fmt(cap)} px"))
    power, data = [len(g["cabinets"]) for g in p["power"]], [len(g["cabinets"]) for g in p["data"]]
    sizes = lambda xs: " / ".join(map(str, xs))  # noqa: E731
    trace = tr(
        f"电源 {ROUTES[ctx['power_route']]()}：{sizes(power)} 箱，跳线 {p['power_jumpers']} 根 ≈ "
        f"{wiring.metres(p['power_jumper_mm'])} m；网线{GROUPING[ctx['data_grouping']]()}、{ROUTES[ctx['data_route']]()}："
        f"{sizes(data)} 箱，跳线 {p['data_jumpers']} 根 ≈ {wiring.metres(p['data_jumper_mm'])} m",
        f"Power {ROUTES[ctx['power_route']]()}: {sizes(power)} cabinets, {p['power_jumpers']} jumpers ≈ "
        f"{wiring.metres(p['power_jumper_mm'])} m; data by {GROUPING[ctx['data_grouping']]()}, {ROUTES[ctx['data_route']]()}: "
        f"{sizes(data)} cabinets, {p['data_jumpers']} jumpers ≈ {wiring.metres(p['data_jumper_mm'])} m")
    return {
        "outputs": {"power_group_sizes": power, "data_group_sizes": data, "wiring_data_runs": Decimal(len(data)),
                    "power_jumpers": Decimal(p["power_jumpers"]), "power_jumper_m": wiring.metres(p["power_jumper_mm"]),
                    "data_jumpers": Decimal(p["data_jumpers"]), "data_jumper_m": wiring.metres(p["data_jumper_mm"])},
        "check": "BLOCK" if problems else "PASS",
        "note": tr("；", "; ").join(problems),
        "trace": trace,
        "sample": any((ratings.get(c["size"]) or {}).get("sample") for c in p["cells"]),
    }


def _sources(ctx: dict) -> Decimal:
    return ctx.get("signal_sources") or Decimal(1)  # CR-2：没填按 1 路算


def _ceil(a, b) -> int:
    """a ÷ b 向上取整（Decimal 的 // 是向零取整，不能用负号技巧）。"""
    return int((Decimal(a) / Decimal(b)).to_integral_value(rounding=ROUND_CEILING))


def _cards(p: dict, load: Decimal, runs: Decimal) -> int | None:
    """本身带不动时要加装几张发送卡（H2 / H5 / H9 这类，2026-12-04 Jimmy）；够用 0；加满卡槽也不够或不能加卡 None。"""
    cap, ports = Decimal(p["capacity_px"]), Decimal(p["ports"])
    if load <= cap and runs <= ports:
        return 0
    if not (p.get("card_capacity_px") and p.get("card_ports") and p.get("card_slots")):
        return None
    need = max(_ceil(load - cap, p["card_capacity_px"]), _ceil(runs - ports, p["card_ports"]), 0)
    return int(need) if need <= p["card_slots"] else None


def integrated_pick(ctx: dict, catalog: dict) -> dict | None:
    """处理器（含发送）：带载像素、网口、输入路数都够的第一台（首选在前）。输入路数没填的按待核对处理，不挡。
    先找本身就够的；都不够再找加装发送卡后够的（返回的产品带 cards = 张数）。"""
    load, runs, sources = ctx["total_pixels"], ctx["data_runs"], _sources(ctx)
    fits = [(p, _cards(p, load, runs)) for p in catalog.get("processors", [])
            if p.get("sending") and (p.get("inputs") is None or sources <= p["inputs"])]
    for want_cards in (False, True):
        for p, n in fits:
            if n is not None and bool(n) == want_cards:
                return p | {"cards": n}
    return None


def _with_cards(p: dict) -> tuple[Decimal, Decimal, str, str]:
    """加卡后的带载、网口，以及中英文说明。"""
    n = p.get("cards") or 0
    cap = Decimal(p["capacity_px"]) + n * Decimal(p.get("card_capacity_px") or 0)
    ports = Decimal(p["ports"]) + n * Decimal(p.get("card_ports") or 0)
    model = p.get("card_model") or tr("发送卡", "sending card")
    return cap, ports, tr(f"，加装 {n} 张 {model}" if n else "", f", plus {n} × {model}" if n else "")


def _load(load: Decimal, cap) -> str:
    pct = f"{load / Decimal(cap) * 100:.0f} %"
    return f"{load / 1_000_000:.2f} / {Decimal(cap) / 1_000_000:.2f} MP" + tr(f"（{pct}）", f" ({pct})")


def controller_pick(ctx: dict, catalog: dict) -> dict:
    """F11：带载像素和网口数都要够，否则阻断。按产品库顺序取第一款够用的。
    产品库里有够用的处理器（含发送）时，不再单独配控制器（CR-2）。"""
    load, runs = ctx["total_pixels"], ctx["data_runs"]
    if p := integrated_pick(ctx, catalog):
        cap, ports, cards = _with_cards(p)
        return {
            "outputs": {
                "controller": tr(f"已包含在处理器 {p['model']} 里", f"Included in processor {p['model']}"),
                "controller_id": "", "controller_qty": Decimal(0),
                "load_mp": load / 1_000_000, "capacity_mp": cap / 1_000_000, "ports_used": runs, "ports": ports,
            },
            "check": "PASS",
            "note": tr(f"处理器 {p['model']} 含发送{cards}，不单独配控制器",
                       f"Processor {p['model']} has sending built in{cards}; no separate controller"),
            "trace": tr(f"含发送{cards}：{_load(load, cap)}，{_n(runs)} 路 ≤ {_n(ports)} 口",
                        f"With sending{cards}: {_load(load, cap)}, {_n(runs)} runs ≤ {_n(ports)} ports"),
            "sample": p.get("sample", False),
        }
    for c in catalog.get("controllers", []):
        cap, ports = Decimal(c["capacity_px"]), Decimal(c["ports"])
        if load <= cap and runs <= ports:
            return {
                "outputs": {
                    "controller": c["model"], "controller_id": c.get("id"), "controller_qty": Decimal(1),
                    "load_mp": load / 1_000_000, "capacity_mp": cap / 1_000_000,
                    "ports_used": runs, "ports": ports,
                },
                "check": "PASS",
                "note": tr("网口全部用满，备用线没有空余网口", "All ports are used; no free port for the spare cable")
                        if runs == ports else "",
                "trace": tr(f"{fmt(load)} ≤ {fmt(cap)}，且 {_n(runs)} 路 ≤ {_n(ports)} 口",
                            f"{fmt(load)} ≤ {fmt(cap)}, and {_n(runs)} runs ≤ {_n(ports)} ports"),
                "sample": c.get("sample", False),
            }
    # D1（2026-12-04 Jimmy）：一台带不动时按 N 台拆分，台数最少的那款（同样台数按产品库顺序），写待确定
    split = [(c, max(_ceil(load, c["capacity_px"]), _ceil(runs, c["ports"])))
             for c in catalog.get("controllers", [])]
    if split:
        c, n = min(split, key=lambda x: x[1])
        n = Decimal(n)
        cap, ports = n * Decimal(c["capacity_px"]), n * Decimal(c["ports"])
        return {
            "outputs": {"controller": c["model"], "controller_id": c.get("id"), "controller_qty": Decimal(n),
                        "load_mp": load / 1_000_000, "capacity_mp": cap / 1_000_000, "ports_used": runs, "ports": ports},
            "check": "NOTE",
            "note": tr(f"待确定：一台带不动（需要 {fmt(load)} px、{_n(runs)} 口），按 {_n(n)} 台 {c['model']} 拆分，"
                       "请复核每台带哪几路",
                       f"To be confirmed: one unit is not enough ({fmt(load)} px, {_n(runs)} ports needed); split across "
                       f"{_n(n)} × {c['model']}, check which runs each unit drives"),
            "trace": tr(f"{_n(n)} 台 × {fmt(Decimal(c['capacity_px']))} = {fmt(cap)} ≥ {fmt(load)}，"
                        f"{_n(n)} × {_n(Decimal(c['ports']))} = {_n(ports)} 口 ≥ {_n(runs)} 路",
                        f"{_n(n)} × {fmt(Decimal(c['capacity_px']))} = {fmt(cap)} ≥ {fmt(load)}, "
                        f"{_n(n)} × {_n(Decimal(c['ports']))} = {_n(ports)} ports ≥ {_n(runs)} runs"),
            "sample": True,
        }
    return {"check": "BLOCK", "note": tr(f"没有带载和网口都够的控制器：需要 {fmt(load)} px、{_n(runs)} 口",
                                         f"No controller with enough load and ports: needs {fmt(load)} px, {_n(runs)} ports"),
            "sample": True}


def processor_pick(ctx: dict, catalog: dict) -> dict:
    """F13：先找一台够用的处理器（含发送）；找不到再按信号源数量和分辨率选独立处理器（另配 F11 的控制器）。
    多面屏整屏选一台（S5）：ctx 带 processor_outputs（面数），独立处理器的输出路数要够，每面接 1 路；没写输出路数的待核对。"""
    load, runs, sources = ctx["total_pixels"], ctx["data_runs"], _sources(ctx)
    need = ctx.get("processor_outputs")
    notes = [] if "signal_sources" in ctx else [tr("信号源数量没填，按 1 路计算", "Signal sources not filled in; 1 assumed")]
    if p := integrated_pick(ctx, catalog):
        cap, ports, cards = _with_cards(p)
        if load / cap > Decimal("0.9"):
            notes.append(tr("负载超过 90 %，余量偏小", "Load above 90 %; little headroom"))
        if p.get("inputs") is None:
            notes.append(tr("输入路数待核对规格书", "Input count to be checked against the datasheet"))
        return {
            "outputs": {"processor": p["model"], "processor_id": p.get("id"), "processor_qty": Decimal(1),
                        "processor_sending": True, "sending_cards": Decimal(p["cards"]),
                        "sending_card": p.get("card_model") or ""},
            "check": "NOTE" if notes else None, "note": tr("；", "; ").join(notes),
            "trace": tr(f"含发送{cards}：{_load(load, cap)}，{_n(runs)} 路 ≤ {_n(ports)} 口，{_n(sources)} 路信号源",
                        f"With sending{cards}: {_load(load, cap)}, {_n(runs)} runs ≤ {_n(ports)} ports, "
                        f"{_n(sources)} signal sources"),
            "sample": p.get("sample", False),
        }
    for p in catalog.get("processors", []):
        outs = p.get("outputs")
        if (not p.get("sending") and p.get("inputs") and p.get("max_px") and sources <= p["inputs"] and load <= p["max_px"]
                and (need is None or outs is None or need <= outs)):
            trace = tr(f"{_n(sources)} 路信号源，{load / 1_000_000:.2f} MP ≤ {Decimal(p['max_px']) / 1_000_000:.2f} MP",
                       f"{_n(sources)} signal sources, {load / 1_000_000:.2f} MP ≤ {Decimal(p['max_px']) / 1_000_000:.2f} MP")
            if need is not None and outs is None:
                notes.append(tr(f"输出路数待核对规格书（要 ≥ {_n(need)} 路，每面 1 路）",
                                f"Output count to be checked against the datasheet (≥ {_n(need)} needed, one per face)"))
            elif need is not None:
                trace += tr(f"，{_n(Decimal(outs))} 路输出 ≥ {_n(need)} 面", f", {_n(Decimal(outs))} outputs ≥ {_n(need)} faces")
            return {
                "outputs": {"processor": p["model"], "processor_id": p.get("id"), "processor_qty": Decimal(1),
                            "processor_sending": False},
                "check": "NOTE" if notes else None, "note": tr("；", "; ").join(notes), "trace": trace,
                "sample": p.get("sample", False),
            }
    notes.append(tr("产品库里没有输入数、分辨率和输出路数都够的视频处理器",
                    "No video processor in the library with enough inputs, resolution and outputs") if need is not None else
                 tr("产品库里没有输入数和分辨率都够的视频处理器", "No video processor in the library with enough inputs and resolution"))
    return {"check": "NOTE", "note": tr("；", "; ").join(notes), "sample": True}


# 步骤名 → (函数, 需要的名称, 产出的名称)
STEPS = {
    "cabinet_layout": (cabinet_layout, ["width_mm", "height_mm", "cabinet_sizes_mm"],
                       ["cabinets", "layout", "cabinet_counts", "cabinets_w", "cabinet_max_a"]),
    "wiring_layout": (wiring_layout, ["width_mm", "pixel_pitch_mm", "cabinet_counts", "circuits", "usable_a", "chain_max",
                                      "px_per_data_cable", "data_grouping", "wiring_orientation", "power_route",
                                      "data_route"],
                      ["power_group_sizes", "data_group_sizes", "wiring_data_runs", "power_jumpers", "power_jumper_m",
                       "data_jumpers", "data_jumper_m"]),
    "controller_pick": (controller_pick, ["total_pixels", "data_runs"],
                        ["controller", "controller_id", "controller_qty", "load_mp", "capacity_mp", "ports_used", "ports"]),
    "processor_pick": (processor_pick, ["total_pixels", "data_runs"],
                       ["processor", "processor_id", "processor_qty", "processor_sending", "sending_cards", "sending_card"]),
}


# 推荐页上可以手动覆盖的结果（CR-5）：规则编号 → 结果名
OVERRIDABLE = {"F4": ["res_x", "res_y"], "F2": ["modules"], "F3": ["cabinets"], "F10": ["spare_modules"],
               "F5": ["power_kw"], "F6": ["circuits"], "F7": ["power_cables"], "F9": ["data_cables"],
               "F11": ["controller_qty"], "F12": ["db_boxes"]}


# ---- 推荐与 BOQ ----

PRODUCT_INPUTS = ["module_w_mm", "module_h_mm", "cabinet_sizes_mm"]  # 由选定的箱体带出，不用手填
PITCH_TOLERANCE = Decimal("0.01")
_LABELS = {"indoor": ("室内", "indoor"), "outdoor": ("户外", "outdoor"), "rental": ("租赁", "rental"),
           "front": ("前维护", "front service"), "rear": ("后维护", "rear service")}


def _label(value: str) -> str:
    zh, en = _LABELS.get(value, (value, value))
    return tr(zh, en)


def recommend(inputs: dict, library: dict, cabinet_id: str | None = None) -> dict:
    """箱体只从产品库里选：点间距、使用环境、维护方式都对得上，首选在前。可以换成其它符合的型号。"""
    missing = [k for k in ("pixel_pitch_mm", "environment", "maintenance") if inputs.get(k) in (None, "")]
    if missing:
        return {"cabinet": None, "candidates": [], "block": None, "missing": missing}
    pitch = Decimal(str(inputs["pixel_pitch_mm"]))
    cabinets = [p for p in active(library, "cabinet") if p.get("pixel_pitch_mm")]
    # 规格书上的点间距常带三位小数（P1.538、P1.8605），图纸和人写 1.53、1.86：差 0.01 mm 以内算同一个
    candidates = [p for p in cabinets
                  if abs(Decimal(str(p["pixel_pitch_mm"])) - pitch) <= PITCH_TOLERANCE
                  and inputs["environment"] in p["scenes"] and p["maintenance"] in (inputs["maintenance"], "both")]
    # 2026-11-28：规格书批量导入的箱体常缺模组 / 箱体尺寸，选上了就一路「还缺：模组宽」。
    # 资料齐的排前面（首选优先）；人点名的照用；只剩缺资料的才用，并说清缺什么、去产品库补
    candidates.sort(key=lambda p: (bool(_incomplete(p)), p["status"] != "preferred"))
    chosen = next((p for p in candidates if p["id"] == cabinet_id), candidates[0] if candidates else None)
    env, svc = _label(inputs["environment"]), _label(inputs["maintenance"])
    where = f"P{_n(pitch)} · {env} · {svc}"
    if chosen and (gaps := _incomplete(chosen)):
        names = tr("、", ", ").join(gaps)
        return {"cabinet": chosen, "candidates": candidates, "missing": [],
                "block": tr(f"产品库里的箱体 {name(chosen)} 没填{names}，算不了排布。请到产品库补上（或用「规格书批量导入」重读它的规格书），"
                            "或换一个资料齐的箱体",
                            f"Cabinet {name(chosen)} in the Product Library has no {names}, so the layout cannot be calculated. "
                            "Fill it in the Product Library (or re-read its datasheet with Import datasheets), or pick another cabinet")}
    have = "、".join(sorted({f"P{_n(Decimal(str(p['pixel_pitch_mm'])))}" for p in cabinets
                             if inputs["environment"] in p["scenes"]}, key=lambda s: Decimal(s[1:]))) or "—"
    block = None if chosen else tr(f"产品库里没有符合的箱体：{where}。库里现有（{env}）：{have}。"
                                   "请先在产品库添加这个箱体，或改点间距",
                                   f"No matching cabinet in the library: {where}. In the library ({env}): "
                                   f"{have.replace('、', ', ')}. Add this cabinet in the Product Library first, or change the pitch")
    return {"cabinet": chosen, "candidates": candidates, "block": block, "missing": []}


def _incomplete(cabinet: dict) -> list[str]:
    """排布要用、产品库里却没填的：模组宽 / 高、箱体尺寸。"""
    need = (("module_w_mm", ("模组宽", "module width")), ("module_h_mm", ("模组高", "module height")),
            ("cabinet_sizes_mm", ("箱体尺寸", "cabinet size")))
    return [tr(*label) for key, label in need if not cabinet.get(key)]


def product_inputs(cabinet: dict | None) -> dict:
    return {k: cabinet[k] for k in PRODUCT_INPUTS if cabinet and cabinet.get(k) is not None}


def catalog(library: dict, cabinet: dict | None) -> dict:
    """规则引擎用到的产品：选定的箱体，以及按首选顺序排好的控制器、视频处理器。"""
    return {
        "cabinet": {"model": name(cabinet), "brightness_nits": cabinet.get("brightness_nits"),
                    "sample": cabinet.get("sample", False), "max": cabinet.get("cabinet_max") or {}} if cabinet else {},
        "controllers": [{"id": c["id"], "model": name(c), "capacity_px": c["capacity_px"], "ports": c["ports"],
                         "sample": c.get("sample", False)}
                        for c in active(library, "controller") if c.get("capacity_px") and c.get("ports")],
        "processors": [{"id": p["id"], "model": name(p), "inputs": p.get("inputs"), "max_px": p.get("max_px"),
                        "outputs": p.get("outputs"),
                        "sending": bool(p.get("sending")), "capacity_px": p.get("capacity_px"), "ports": p.get("ports"),
                        "card_model": p.get("card_model"), "card_capacity_px": p.get("card_capacity_px"),
                        "card_ports": p.get("card_ports"), "card_slots": p.get("card_slots"),
                        "sample": p.get("sample", False)}
                       for p in active(library, "processor")
                       if (p.get("sending") and p.get("capacity_px") and p.get("ports")) or (p.get("inputs") and p.get("max_px"))],
    }


def boq(values: dict, cabinet: dict | None, inputs: dict, library: dict, manual: set = frozenset()) -> list[dict]:
    """内部明细：数量全部来自规则结果，「数量依据」写规则编号。key 用来对应示意图里的设备。
    manual：手动覆盖过的结果名，数量就是这个结果的行标「手动」。"""
    lines = []
    products = {p["id"]: p for p in library["products"]}

    def add(key, item, model, qty, unit, why, rule, included=False, name=None):
        if qty is not None:
            lines.append({"key": key, "item": item, "model": model, "qty": qty, "unit": unit, "why": why,
                          "rule": rule, "included": included, "manual": name in manual})

    if cabinet:
        m = cabinet["model"]
        for i, (w, h, n) in enumerate(values.get("cabinet_counts") or []):
            add(f"{cabinet['id']}:{w}x{h}", tr("箱体", "LED cabinet") + f" {w} × {h}", m, n, tr("个", "pcs"),
                (tr("主尺寸，", "main size, ") if i == 0 else "") + "F3", "F3")
        add(f"{cabinet['id']}:module", tr("备用模组", "Spare modules") + f" {cabinet['module_w_mm']} × {cabinet['module_h_mm']}",
            m, values.get("spare_modules"), tr("块", "pcs"), "F10", "F10", name="spare_modules")
        if values.get("cabinets") is not None:
            psu, rx = cabinet.get("psu_per_cabinet") or 1, cabinet.get("rx_per_cabinet") or 1
            inside = tr("箱内", "In cabinet")
            add("", tr("电源", "Power supply"), inside, values["cabinets"] * psu, tr("个", "pcs"),
                tr(f"每箱 {psu} 个", f"{psu} per cabinet"), "F3", included=True)
            add("", tr("接收卡", "Receiving card"), inside, values["cabinets"] * rx, tr("张", "pcs"),
                tr(f"每箱 {rx} 张", f"{rx} per cabinet"), "F3", included=True)
        add(f"{cabinet['id']}:psu", tr("备用电源", "Spare PSU"), m, values.get("spare_psu"), tr("个", "pcs"), "F8", "F8")
        add(f"{cabinet['id']}:rx", tr("备用接收卡", "Spare receiving card"), m, values.get("spare_rx_cards"), tr("张", "pcs"),
            "F8", "F8")
    if values.get("controller_id") in products:
        add(values["controller_id"], tr("控制器", "Controller"), products[values["controller_id"]]["model"],
            values["controller_qty"], tr("台", "units"),
            f"{values['load_mp']:.2f} / {values['capacity_mp']:.2f} MP" + tr("，", ", ") + "F11", "F11", name="controller_qty")
    if values.get("processor_id") in products:
        sources = inputs.get("signal_sources") or 1
        add(values["processor_id"], tr("视频处理器（含发送）", "Video processor with sending") if values.get("processor_sending")
            else tr("视频处理器", "Video processor"), products[values["processor_id"]]["model"],
            values["processor_qty"], tr("台", "units"), tr(f"{sources} 路信号源，F13", f"{sources} signal sources, F13"), "F13")
        if values.get("sending_cards"):  # H2 / H5 / H9 加装的发送卡
            add(f"{values['processor_id']}:card", tr("发送卡（加装在处理器里）", "Sending card (in the processor)"),
                values.get("sending_card") or "—", values["sending_cards"], tr("张", "pcs"),
                tr("处理器本身带不动，按带载 / 网口加卡，F13", "Added for load / ports, F13"), "F13", name="sending_cards")
    if values.get("circuits") is not None:
        c = values["circuits"]
        add("power_cable", tr("电源线", "Power cable"), "—", values.get("power_cables"), tr("路", "runs"),
            tr(f"{c} 回路 + 备用，F7", f"{c} circuits + spare, F7"), "F7", name="power_cables")
        add("db_box", tr("配电箱（含 MCB）", "DB box with MCB"), tr("定制", "Custom"), values.get("db_boxes"), tr("个", "pcs"),
            tr(f"{c} 回路，F12", f"{c} circuits, F12"), "F12", name="db_boxes")
    if values.get("data_runs") is not None:
        r = values["data_runs"]
        add("data_cable", tr("数据线", "Data cable"), "Cat6", values.get("data_cables"), tr("路", "runs"),
            tr(f"{r} 路 + 备用，F9", f"{r} runs + spare, F9"), "F9", name="data_cables")
    if values.get("installation_items"):
        add(f"install:{inputs.get('installation')}", text(values["installation_items"]), "—", 1, tr("套", "set"), "F16", "F16")
    return lines


# 客户版 BOQ 模板里能用的 {名字}：输入、规则结果，加上下面这些由它们换个写法得到的值（不另算数量）
ENVIRONMENT_LABEL = {"indoor": "Indoor", "outdoor": "Outdoor", "rental": "Rental"}
INSTALLATION_LABEL = {"wall": "on wall", "floor": "on floor stand", "hanging": "hanging", "embedded": "embedded"}
BOQ_EXTRA = ["environment_label", "installation_label", "cabinet_model", "cabinet_sizes", "brightness_nits",
             "aspect_ratio", "load_pct", "power_spares", "data_spares", "processor_title",
             "mcb_a", "power_cable_mm2"]  # 后两个是规则参数（空开、线径），BOQ 接线规格行要写（CR-13）


def boq_context(values: dict, cabinet: dict | None, inputs: dict) -> dict:
    ctx = {**inputs, **product_inputs(cabinet), **values}
    ctx["signal_sources"] = inputs.get("signal_sources") or 1  # 没填按 1 路算（和 F13 一致）
    ctx["processor_title"] = "Video processor with sending" if values.get("processor_sending") else "Video processor"
    ctx["environment_label"] = ENVIRONMENT_LABEL.get(inputs.get("environment"))
    ctx["installation_label"] = INSTALLATION_LABEL.get(inputs.get("installation"))
    if cabinet:
        ctx["cabinet_model"] = cabinet["model"]
        ctx["brightness_nits"] = cabinet.get("brightness_nits")
        ctx["cabinet_sizes"] = " / ".join(f"{w} × {h}" for w, h, _ in values.get("cabinet_counts") or [])
    if values.get("res_x") and values.get("res_y"):
        g = math.gcd(int(values["res_x"]), int(values["res_y"]))
        ctx["aspect_ratio"] = f"{int(values['res_x']) // g}:{int(values['res_y']) // g}"
    if values.get("capacity_mp"):
        ctx["load_pct"] = round(values["load_mp"] / values["capacity_mp"] * 100)
    if values.get("power_cables") is not None and values.get("circuits") is not None:
        ctx["power_spares"] = values["power_cables"] - values["circuits"]
    for k in ("power_jumper_m", "data_jumper_m"):  # 跳线长度精确到 0.1 m，写进 BOQ 时保留一位小数（CR-13）
        if values.get(k) is not None:
            ctx[k] = f"{float(values[k]):.1f}"
    if values.get("data_cables") is not None and values.get("data_runs") is not None:
        ctx["data_spares"] = values["data_cables"] - values["data_runs"]
    return ctx


SUGGEST_LABEL = {"recommended": lambda: tr("推荐", "Recommended"), "headroom": lambda: tr("余量大", "More headroom"),
                 "no": lambda: tr("不推荐", "Not recommended")}


def suggest(values: dict, inputs: dict, library: dict) -> list[dict]:
    """CR-2：产品库里没有够用的处理器 / 控制器时，从参考型号表给出建议型号（未入库，数值待核对规格书）。
    第一款够用的标「推荐」，再大的标「余量大」，不够的写明哪里不够；由人选，点一下加进产品库。"""
    load, runs = values.get("total_pixels"), values.get("data_runs")
    qty = values.get("controller_qty")
    if load is None or runs is None or (qty is not None and qty <= 1 and values.get("processor_id")):  # 拆成几台时也给单台建议
        return []
    in_library, sources = {p["id"] for p in library["products"]}, inputs.get("signal_sources") or 1
    out, found = [], False
    for p in sorted(load_reference(library["business_line"]), key=lambda p: p["capacity_px"]):
        if p["id"] in in_library:
            continue
        why = [w for ok, w in ((load <= p["capacity_px"], tr("带载不够", "not enough load")),
                               (runs <= p["ports"], tr("网口不够", "not enough ports")),
                               (p.get("inputs") is None or sources <= p["inputs"], tr("输入路数不够", "not enough inputs")))
               if not ok]
        pct = round(load / p["capacity_px"] * 100)
        status = "no" if why else "headroom" if found else "recommended"
        found = found or not why
        out.append({"id": p["id"], "model": name(p), "capacity_px": p["capacity_px"], "ports": p["ports"],
                    "ports_used": runs, "load_pct": pct, "status": status, "label": SUGGEST_LABEL[status](),
                    "reason": tr("、", ", ").join(why), "note": tr("余量偏小", "little headroom") if not why and pct > 90 else "",
                    "remark": text(p.get("remark", ""))})
    return out


def source_label(inputs: dict) -> str:
    """CR-17：信号源框写清楚接的是什么（01 的「主要播放什么」）。"""
    return {"meeting": tr("电脑（HDMI）", "PC (HDMI)"), "ads": tr("播放盒 / 媒体播放器", "Media player"),
            "both": tr("电脑 + 播放盒", "PC + media player"), "live": tr("摄像机信号", "Camera feed")
            }.get(inputs.get("usage_play"), tr("播放器或电脑", "Player or PC"))


def diagram(values: dict, boq_lines: list[dict], inputs: dict, cabinet: dict | None, library: dict,
            suggestions: list[dict] | None = None, manual: set = frozenset()) -> dict | None:
    """Level 1 / Level 2 示意图由 BOQ 生成：每台设备、每条线缆都对应 BOQ 行。
    业主提供（supply=owner）或随设备附带（supply=included）的不进 BOQ，会在图上标出来（示例假设，清单 H4）。"""
    if not cabinet or values.get("cabinets") is None:
        return None
    products = {p["id"]: p for p in library["products"]}
    nodes = {"source": {"title": tr("信号源", "Content source"), "model": source_label(inputs),
                        "qty": inputs.get("signal_sources") or 1,
                        "detail": "", "boq": [], "supply": "owner"}}
    # 处理器 / 控制器选不出来（F13 / F11）时保留位置并标出，不能悄悄从图上消失；有建议型号就写在框里
    missing = {"model": "—", "qty": "", "boq": [], "supply": "missing"}
    fits = [x["model"] for x in suggestions or [] if x["status"] != "no"]
    hint = (tr(f"建议型号：{' / '.join(fits)}（含发送，未入库）", f"Suggested: {' / '.join(fits)} (with sending, not in library)")
            if fits else "")
    sending = bool(values.get("processor_sending"))
    if values.get("processor_id") in products:
        pct = values["load_mp"] / values["capacity_mp"] * 100 if sending else 0
        nodes["processor"] = {
            "title": tr("处理器（含发送）", "Processor with sending") if sending else tr("视频处理器", "Video processor"),
            "model": products[values["processor_id"]]["model"], "qty": values["processor_qty"],
            "detail": tr(f"{values['ports_used']} / {values['ports']} 口 · 负载 {pct:.0f} %",
                         f"{values['ports_used']} / {values['ports']} ports · load {pct:.0f} %")
            if sending else "", "boq": [values["processor_id"]], "supply": "boq"}
    else:
        nodes["processor"] = missing | {"title": tr("视频处理器", "Video processor"), "detail": hint or tr(
            "F13 未选出（缺输入或产品库没有合适的）", "F13 not selected (missing inputs or nothing suitable in the library)")}
    # 用处理器（含发送）时不画控制器；处理器、控制器都没有而有建议的一体机时，也只画三个框
    # 控制器在 BOQ 里（例：一台带不动拆成几台，D1）就一定画出来
    if not sending and (values.get("controller_id") in products or not (nodes["processor"]["supply"] == "missing" and hint)):
        nodes["controller"] = {"title": tr("控制器", "Controller"), "model": products[values["controller_id"]]["model"],
                               "qty": values["controller_qty"],
                               "detail": tr(f"{values['ports']} 口", f"{values['ports']} ports") + f" · {values['capacity_mp']:.1f} MP",
                               "boq": [values["controller_id"]], "supply": "boq"
                               } if values.get("controller_id") in products else missing | {
            "title": tr("控制器", "Controller"),
            "detail": hint or tr("F11 阻断：产品库里没有合适的", "F11 blocked: nothing suitable in the library")}
    w, h = inputs.get("width_mm"), inputs.get("height_mm")
    nodes["screen"] = {"title": tr("LED 屏", "LED wall"), "model": cabinet["model"],
                       "qty": tr(f"{values['cabinets']} 个箱体", f"{values['cabinets']} cabinets"),
                       "detail": f"{w} × {h} · P{inputs.get('pixel_pitch_mm')}",
                       "boq": [f"{cabinet['id']}:{cw}x{ch}" for cw, ch, _ in values.get("cabinet_counts") or []],
                       "supply": "boq"}
    if values.get("db_boxes") is not None:
        nodes["db_box"] = {"title": tr("配电箱", "DB box"), "model": tr("定制", "Custom"), "qty": values["db_boxes"],
                           "detail": tr("每回路一个 MCB", "One MCB per circuit") + f" · {values.get('power_kw', 0):.2f} kW",
                           "boq": ["db_box"], "supply": "boq"}
    chain = [n for n in ("source", "processor", "controller", "screen") if n in nodes]
    links = []
    for a, b in zip(chain, chain[1:]):
        if b == "screen":
            if values.get("data_runs") is not None:
                links.append({"from": a, "to": b, "cable": "Cat6", "qty": f"{values['data_runs']} + {values['data_cables'] - values['data_runs']} " + tr("备用", "spare"),
                              "boq": "data_cable", "supply": "boq"})
        elif a == "source":
            links.append({"from": a, "to": b, "cable": "HDMI", "qty": str(nodes["source"]["qty"]), "boq": None, "supply": "owner"})
        else:
            links.append({"from": a, "to": b, "cable": "HDMI", "qty": "1", "boq": None, "supply": "included"})
    if "db_box" in nodes and values.get("power_cables") is not None:
        links.append({"from": "db_box", "to": "screen", "cable": tr("电源线", "Power cable"),
                      "qty": f"{values['circuits']} + {values['power_cables'] - values['circuits']} " + tr("备用", "spare"),
                      "boq": "power_cable", "supply": "boq"})
    for key, names in (("controller", {"controller_qty"}), ("screen", {"cabinets"}), ("db_box", {"db_boxes"})):
        if key in nodes:
            nodes[key]["manual"] = bool(names & manual)  # 数量是手动值（CR-5）
    for x in links:
        x["manual"] = bool({"data_cable": {"data_cables"}, "power_cable": {"circuits", "power_cables"}}.get(x["boq"], set()) & manual)
    keys = {line["key"] for line in boq_lines if line["key"]}
    paren = lambda x: tr(f"（{x}）", f" ({x})")  # noqa: E731
    unmatched = [n["title"] + paren(k) for n in nodes.values() if n["supply"] == "boq" for k in n["boq"] if k not in keys]
    unmatched += [n["title"] + paren(n["detail"]) for n in nodes.values() if n["supply"] == "missing"]
    unmatched += [x["cable"] + paren(x["boq"]) for x in links if x["supply"] == "boq" and x["boq"] not in keys]
    return {"chain": chain, "power": "db_box" if "db_box" in nodes else None, "nodes": nodes, "links": links,
            "unmatched": unmatched}
