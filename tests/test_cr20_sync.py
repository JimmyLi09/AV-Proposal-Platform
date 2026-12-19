"""CR-20：资料库关联同步。批准的方案进历史案例；以往项目的记录采用 / 撤销同步历史案例；
标准答案对规则修改做回归（变差列出来，不阻断）。读图样本的同步见 test_cr19_samples。"""
import copy

from test_cr8_knowledge import c, items, scan  # noqa: F401  (fixture)
from test_step6_deck import client  # noqa: F401  (fixture)

from conftest import official


def test_approved_proposal_becomes_a_case(client):  # noqa: F811
    official(client, client.base)
    client.post(f"{client.base}/submit")
    assert client.get("/api/cases/LED").json()["items"] == []  # 没批准不加
    client.post(f"{client.base}/approve", json={})
    rows = client.get("/api/cases/LED").json()["items"]
    assert len(rows) == 1
    r = rows[0]
    assert (r["source"], r["status"], r["name"], r["proposal_id"]) == ("platform", "approved", "143-Royal Plaza LED", client.proposal)
    assert r["width_mm"] and r["height_mm"] and r["pitch"] and r["remarks"] == "v1"


def test_adopted_project_record_syncs_to_cases_and_undo_removes_it(c):  # noqa: F811
    scan(c)
    rec = next(i for i in items(c, "project") if i["key"] == "143-Royal Plaza")
    c.post(f"/api/kb/items/{rec['id']}/adopt")
    kb = [x for x in c.get("/api/cases/LED").json()["items"] if x["source"] == "kb"]
    assert len(kb) == 1 and kb[0]["name"] == "143-Royal Plaza" and kb[0]["power_cable"] == "5"
    pj = next(i for i in items(c, "project") if i["key"] == "114 Showroom")
    c.post(f"/api/kb/items/{pj['id']}/adopt")
    assert [x["name"] for x in c.get("/api/cases/PJ").json()["items"]] == ["114 Showroom"]
    c.post(f"/api/kb/items/{rec['id']}/undo")
    assert [x for x in c.get("/api/cases/LED").json()["items"] if x["source"] == "kb"] == []


def test_rule_edits_are_checked_against_standard_answers(c):  # noqa: F811
    scan(c)
    assert c.post("/api/rules/LED/standard-check", json={}).json()["projects"] == []  # 记录还没采用
    rec = next(i for i in items(c, "project") if i["key"] == "143-Royal Plaza")
    c.post(f"/api/kb/items/{rec['id']}/adopt")
    now = c.post("/api/rules/LED/standard-check", json={}).json()
    p = now["projects"][0]
    assert p["key"] == "143-Royal Plaza" and (p["now"], p["new"], p["total"]) == (4, 4, 7) and now["worse"] == []

    rules = c.get("/api/rules/LED").json()
    count = copy.deepcopy(rules["content"])
    next(x for x in count["params"] if x["name"] == "data_grouping")["value"] = "count"
    better = c.post("/api/rules/LED/standard-check", json={"content": count}).json()["projects"][0]
    assert better["new"] > better["now"]
    assert c.get("/api/rules/LED/versions").json()[0]["version"] == rules["version"]  # 只对比，不保存

    saved = c.post("/api/rules/LED", json={"base_id": rules["id"], "reason": "按箱数", "content": count}).json()
    worse = c.post("/api/rules/LED/standard-check", json={"content": rules["content"]}).json()
    assert worse["version"] == saved["version"] and worse["worse"] == ["143-Royal Plaza"]
    lost = [r["name"] for r in worse["projects"][0]["rows"] if r["match_now"] and not r["match_new"]]
    assert lost  # 列出是哪几条变差
