"""开发清单 R1：「没认出来」清单。"""
from test_cr9_flow import new_project, start

from app.unread import hints


def test_hints_pick_size_like_wordings():
    text = "LED SCREEN 4480 x 2560\nW4480 H2560\n3200 [1280]\nPage 2\n2026"
    assert hints(text) == ["4480 x 2560", "W4480", "H2560", "3200 [1280]", "2026"]
    assert hints(None) == []


def test_unrecognised_files_are_listed_by_business_line(tmp_path):
    from PIL import Image

    c = start(tmp_path)
    p, base = new_project(c)  # LED 方案
    path = tmp_path / "render.png"
    Image.new("RGB", (400, 300), "white").save(path)
    assert c.post(f"/api/projects/{p['id']}/files", files={"files": ("render.png", path.read_bytes())}).status_code == 201
    out = c.get("/api/unread?line=LED").json()
    assert [i["filename"] for i in out["items"]] == ["render.png"] and out["counts"]["C"] == 1
    item = out["items"][0]
    assert item["project"] == p["name"] and item["proposal_id"] and item["hints"] == []
    assert c.get("/api/unread?line=PJ").json()["items"] == []
    assert len(c.get("/api/unread?line=all").json()["items"]) == 1
