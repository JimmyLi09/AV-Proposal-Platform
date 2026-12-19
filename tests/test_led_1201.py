"""2026-12-01 LED：多面屏每面先选尺寸（R6）、输入超出常见范围标黄、产品库「待补」看板（F4）、05 提示升级规则版本（F1）。"""
from test_cr7_api import gmc_inputs, put_inputs, start

from app.products.gaps import gaps
from app.rules import led


def test_each_face_size_is_picked_first(tmp_path):
    """R6：多面屏某一面不是模组整数倍时，系统先选最近的尺寸（待确定），不再按面阻断；方案「风险与假设」写明。"""
    c = start(tmp_path, "LED")
    inputs = gmc_inputs()
    inputs["faces"][1]["width_mm"] = 8100  # 不是 320 模组的整数倍
    v = put_inputs(c, inputs)
    assert v["result"]["auto"] == {"B.width_mm": {"from": 8100, "to": 8000, "options": [8000, 8320]}}
    assert v["result"]["faces"][1]["width_mm"] == 8000
    assert "模组整数倍" not in v["flow"]["gates"]["05"]  # 示例库控制器带不动另说（F11）


def test_odd_inputs_are_flagged_not_blocking(tmp_path):
    """单位填错的典型：屏宽填成米、亮度 60（8SW）、多面屏某面高填成米——标黄提醒，照样能算。"""
    assert [w["field"] for w in led.sanity({"width_mm": 4.48, "height_mm": 2560, "brightness_required_nits": 60,
                                             "viewing_distance_m": [4, 6]})] == ["width_mm", "brightness_required_nits"]
    assert led.sanity({"viewing_distance_m": [4000, 6000]})[0]["field"] == "viewing_distance_m"
    assert led.sanity({"faces": [{"id": "A", "width_mm": 4480, "height_mm": 2.56}]})[0]["field"] == "A.height_mm"
    c = start(tmp_path, "LED")
    inputs = gmc_inputs() | {"brightness_required_nits": 60}
    v = put_inputs(c, inputs)
    assert [w["field"] for w in v["flow"]["warnings"]] == ["brightness_required_nits"] and v["result"]["faces"]


def test_library_gaps_board():
    """F4：在用的产品缺了什么、缺了会怎样；缺了就算不了的排前面，停用的不列。"""
    products = [
        {"id": "OK", "category": "cabinet", "status": "approved", "pixel_pitch_mm": 2.5, "module_w_mm": 320, "module_h_mm": 160,
         "cabinet_sizes_mm": [[640, 480]], "cabinet_max": {"640x480": {"a": 1, "w": 200}}, "brightness_nits": 800, "datasheet": "a.pdf"},
        {"id": "P1.875", "category": "cabinet", "status": "approved", "pixel_pitch_mm": 1.875, "module_w_mm": 240, "module_h_mm": 120,
         "cabinet_sizes_mm": [], "brightness_nits": 422500, "datasheet": "b.docx"},
        {"id": "IC-25", "category": "cabinet", "status": "preferred", "sample": True, "pixel_pitch_mm": 2.5, "module_w_mm": 320,
         "module_h_mm": 160, "cabinet_sizes_mm": [[640, 480]], "brightness_nits": 800},
        {"id": "OLD", "category": "cabinet", "status": "retired"},
    ]
    out = gaps("LED", products)
    assert [g["id"] for g in out if not g.get("missing")] == ["P1.875", "IC-25"]  # 另外 CR-18 列出还没入库的辅材
    texts = " ".join(i["text"] for i in out[0]["items"])
    assert "缺箱体尺寸 → 算不了" in texts and "缺每箱最大电流 / 功率" in texts and "422500 不像亮度" in texts
    assert any("示例产品还在用（首选" in i["text"] for i in out[1]["items"])
    assert gaps("PJ", products) == []


def test_design_page_offers_rule_upgrade(tmp_path):
    """F1：建项后规则集出了新版本，05 的数据里带 upgrades（界面在 05 顶部提示升级），升级后用新版本重算。"""
    c = start(tmp_path, "LED")
    v = put_inputs(c, gmc_inputs())
    rules = c.get("/api/rules/LED").json()
    content = rules["content"]
    next(p for p in content["params"] if p["name"] == "spare_module_ratio")["value"] = 0.06
    assert c.post("/api/rules/LED", json={"content": content, "base_id": rules["id"], "reason": "新版本"}).status_code == 201
    v = c.get(f"/api/proposals/{c.proposal}").json()
    assert list(v["flow"]["upgrades"]) == ["rules"]
    v = c.post(f"/api/proposals/{c.proposal}/upgrade", json={"parts": ["rules"]}).json()
    assert v["flow"]["upgrades"] == {} and v["rules_version"] == c.get("/api/rules/LED").json()["version"]


def test_width_typed_in_metres_does_not_crash():
    """屏宽填成米（13.5）：原来吸附成 0 宽、F3 崩溃，整页打不开；现在先选一块模组宽（待确定），并标黄提醒。"""
    import json

    from app.rules.engine import calculate, load_seed

    content, case = load_seed("LED")
    library = json.load(open("app/products/seed_led.json", encoding="utf-8"))
    out = calculate(content, library, case["input"] | {"width_mm": 13.5})
    assert out["auto"]["width_mm"]["to"] == 320 and not any(r["error"] for r in out["rules"])
    assert led.sanity({"width_mm": 13.5})[0]["field"] == "width_mm"
