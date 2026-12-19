"""从 3000 迁入 AV 记录：只读 3000 的数据库；LED / 投影各一个方案；05 配置带成待确认的输入；用途照搬；图纸复制；同一项目只迁一次。"""
import hashlib
import json
import sqlite3

from test_cr14_vision import SAMPLE
from test_cr9_flow import new_project, start


def fake3000(root):
    root.mkdir()
    con = sqlite3.connect(root / "audax.db")
    con.executescript("""
      CREATE TABLE projects (id TEXT PRIMARY KEY, data TEXT NOT NULL, created_at INTEGER, updated_at INTEGER);
      CREATE TABLE av_inquiry (project_id TEXT PRIMARY KEY, location TEXT, notes TEXT, lines TEXT, packs TEXT,
                               created_by TEXT, created_at INTEGER, answers TEXT NOT NULL DEFAULT '{}');
      CREATE TABLE av_config (id INTEGER PRIMARY KEY, project_id TEXT, line TEXT, pack_version TEXT, drawing_id INTEGER,
                              cfg TEXT, summary TEXT, created_by TEXT, created_at INTEGER);
      CREATE TABLE av_config_draft_u (project_id TEXT, line TEXT, user_id INTEGER, cfg TEXT, drawing_id INTEGER,
                                      updated_by TEXT, updated_at INTEGER);
      CREATE TABLE av_upload (id INTEGER PRIMARY KEY, project_id TEXT, file_name TEXT, size INTEGER, status TEXT,
                              uploaded_by TEXT, uploaded_at INTEGER);
    """)
    projects = [("p1", {"name": "8SW Media Wall", "client": "Perennials", "serial": 151}, ["led", "elv"], {"play_use": "ads", "pc_by": "us"}),
                ("p2", {"name": "Senja Showflat", "client": "CDL", "serial": 147}, ["projector"], {}),
                ("p3", {"name": "143-Royal Plaza Lobby LED", "client": "Royal Plaza"}, ["led"], {}),
                ("p4", {"name": "Solar only", "client": "X", "serial": 160}, ["pv"], {})]
    for i, (pid, data, lines, answers) in enumerate(projects):
        con.execute("INSERT INTO projects VALUES (?, ?, 0, 0)", (pid, json.dumps(data)))
        con.execute("INSERT INTO av_inquiry VALUES (?, 'Lobby', '', ?, '{}', 'JM', ?, ?)", (pid, json.dumps(lines), i, json.dumps(answers)))
    con.execute("INSERT INTO av_config VALUES (1, 'p1', 'led', 'led@1.1', NULL, ?, '{}', 'JM', 5)", (json.dumps(
        {"led_opening_w": 4800, "led_opening_h": 2700, "led_pitch": 1.86, "led_screen_type": "in_fixed",
         "led_install": "steel", "led_maintain": "front", "led_view_min": 3.0}),))
    con.execute("INSERT INTO av_config_draft_u VALUES ('p2', 'projector', 1, ?, NULL, 'JM', 6)", (json.dumps(
        {"prj_image_w": 18325.0, "prj_image_h": 3000, "prj_ambient_lux": 150}),))
    con.execute("INSERT INTO av_upload VALUES (7, 'p1', 'wall.png', ?, 'parsed', 'JM', 1)", (len(SAMPLE.read_bytes()),))
    con.commit()
    con.close()
    (root / "av-files" / "7").mkdir(parents=True)
    (root / "av-files" / "7" / "wall.png").write_bytes(SAMPLE.read_bytes())
    return root


def test_preview_and_import(tmp_path):
    src = fake3000(tmp_path / "pm3000")
    before = hashlib.sha256((src / "audax.db").read_bytes()).hexdigest()
    c = start(tmp_path / "avp")
    new_project(c)  # 143-Royal Plaza Lobby LED 已在 8081
    items = {x["id"]: x for x in c.get(f"/api/import3000?folder={src}").json()["items"]}
    assert items["p1"]["project_no"] == "151" and items["p1"]["usage"] == {"usage_play": "ads", "usage_pc": "us"}
    led = items["p1"]["lines"][0]
    assert led["inputs"] == {"width_mm": 4800, "height_mm": 2700, "pixel_pitch_mm": 1.86, "environment": "indoor",
                             "maintenance": "front", "viewing_distance_m": 3}  # steel 看不出落地还是挂墙：不带
    assert items["p1"]["lines"][1] == {"code": "elv", "line": None, "inputs": {}, "config_by": None, "draft": False}
    assert items["p2"]["lines"][0]["draft"] and items["p2"]["lines"][0]["inputs"]["wall_width_mm"] == 18325
    assert items["p3"]["exists"] and not items["p4"]["importable"]

    r = c.post("/api/import3000", json={"folder": str(src), "ids": ["p1", "p2", "p4"]}).json()
    assert r["count"] == 2
    again = c.post("/api/import3000", json={"folder": str(src), "ids": ["p1"]}).json()
    assert again["count"] == 0  # 同一项目只迁一次

    projects = {p["name"]: p for p in c.get("/api/projects").json()}
    p1 = projects["8SW Media Wall"]
    assert p1["project_no"] == "151" and [x["business_line"] for x in p1["proposals"]] == ["LED"]
    view = c.get(f"/api/proposals/{p1['proposals'][0]['id']}").json()
    assert view["rev"]["inputs"]["width_mm"] == 4800 and view["rev"]["inputs"]["usage_play"] == "ads"
    meta = view["rev"]["input_meta"]["width_mm"]
    assert meta["source"] == "file" and meta["confidence"] == "medium" and meta["filename"] == "3000 · 8SW Media Wall"
    assert "width_mm" in view["pending"]  # 要逐个确认
    assert [f["filename"] for f in view["files"]] == ["wall.png"]
    assert hashlib.sha256((src / "audax.db").read_bytes()).hexdigest() == before  # 3000 一点没改

    done = {x["id"]: x for x in c.get("/api/import3000").json()["items"]}  # 记住了文件夹
    assert done["p1"]["imported"]["project_id"] == p1["id"]


def test_missing_folder(tmp_path):
    c = start(tmp_path)
    assert c.get(f"/api/import3000?folder={tmp_path / 'nope'}").status_code == 422
    d = c.get("/api/import3000").json()  # 默认路径（deploy.yaml）在测试机上不存在：不报错
    assert d["items"] == [] and d["missing"]
