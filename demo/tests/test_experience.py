"""Step 6: experience extraction, confirmation, replay validation and publish (§8.5, §8.6, §6.7, §7.5)."""
import json

import pytest

from backend.engine import advice
from backend.offline import experience as X
from backend.offline import recognize
from backend.offline import validate as VAL
from backend.ontology import versions as V


@pytest.fixture(scope="module")
def lib(history_data):
    d, con = history_data
    recognize.main(["--db", str(d / "demo.db")])
    con.execute("DELETE FROM onto_object WHERE version=?", (V.WORKING,))
    con.commit()
    res = X.extract(con)
    return d, con, res, {i["id"]: i for i in X.list_items(con)}


def test_extract_skeleton_classes_and_layers(lib):
    _, con, res, items = lib
    a = [i for i in items.values() if i["type"] == "Experience" and i["attrs"]["bind_to"] == "A"]
    skel = {tuple(i["attrs"]["skeleton"][:2]) for i in a}
    assert ("FEED_UP", "FUEL_UP") in skel and ("FUEL_UP", "FEED_UP") in skel       # 两种做法
    rec = [i for i in a if i["attrs"]["role"] == "recommended"]
    assert rec and all(i["attrs"]["skeleton"][0] == "FEED_UP" for i in rec)
    assert any("另有" in i["attrs"]["text"] for i in rec)
    alt = next(i for i in a if i["attrs"]["role"] == "alternative")
    assert alt["attrs"]["params"]["fuel_delay_s"]["median"] < 0                     # 先提燃料
    for i in a:
        p = i["attrs"]["params"]["feed_step"]
        assert p["p25"] <= p["median"] <= p["p75"]
        assert i["status"] == "draft" and i["attrs"]["evidence"]


def test_params_skip_remainder_rounds_and_sources(lib):
    """块内最后一轮是补齐到上限的零头，不计入提量参数；经验的来源 = 操作记录 + 同一步默认规则的来源（§6.6）。"""
    d, con, _, items = lib
    from backend.offline.data import offline_config
    cfg = offline_config()["extract"]
    rounds = X.all_rounds(con, V.load_version(con))
    ev = {(e["batch"], n) for i in items.values() if i["attrs"].get("bind_to") == "A" for e in i["attrs"].get("evidence", []) for n in e["rounds"]}
    tails = [r for r in rounds if r["block"] == "A" and r["last_in_block"] and (r["batch"], r["no"]) in ev]
    assert tails                                                              # 零头轮仍作为证据
    a = next(i for i in items.values() if i["attrs"].get("bind_to") == "A" and i["attrs"].get("role") == "recommended")
    assert a["attrs"]["params"]["feed_step"]["p25"] > min(r["feed_step"] for r in tails)
    onto = V.load_version(con)
    rule_src = set(onto.out("RULE-A", "derived_from"))
    for i in items.values():
        if i["attrs"].get("bind_to") == "A":
            assert set(cfg["sources"]) | rule_src <= set(i["attrs"]["sources"])


def test_abnormal_rounds_excluded_and_turned_into_risks(lib):
    _, con, _, items = lib
    bad = {r["id"] for r in con.execute("SELECT id FROM batch WHERE result != 'normal'")}
    for i in items.values():
        if i["type"] == "Experience":
            assert not bad & {e["batch"] for e in i["attrs"]["evidence"]}
    risks = [i for i in items.values() if i["type"] == "RiskPattern"]
    assert {e["batch"] for r in risks for e in r["attrs"]["evidence"]} == bad
    assert all("proposed.feed_step >" in r["attrs"]["trigger"] for r in risks)


def test_status_rules(lib):
    _, con, _, items = lib
    eid = next(i for i in items if i.startswith("EXP-C"))
    with pytest.raises(ValueError):
        X.set_status(con, eid, "published")                    # 只能经回放验证发布
    X.update(con, eid, {"text": "改过的文本"})
    with pytest.raises(ValueError):
        X.update(con, eid, {"evidence": []})                    # 证据不可手改
    X.set_status(con, eid, "rejected")
    assert X.extract(con)["kept"] == [eid]                      # 重新提取不覆盖已处理条目
    X.set_status(con, eid, "draft")


def test_validate_and_publish(lib):
    d, con, _, items = lib
    rec = next(i for i, x in items.items() if x["attrs"].get("bind_to") == "A" and x["attrs"].get("role") == "recommended"
               and x["attrs"].get("hv_level") == "正常")
    trip_risk = next(i for i, x in items.items() if x["type"] == "RiskPattern" and "停车" in x["attrs"]["message"])
    before = V.current_version(con)
    rep = VAL.validate(con, d / "demo.db")
    assert rep["passed"] and not rep["can_publish"]             # 没有已确认条目时不发布
    for i in (rec, trip_risk):
        X.set_status(con, i, "confirmed")
    rep = VAL.publish(con, d / "demo.db")
    assert rep["boundary"]["mean_dev_s"] < 60 and rep["published"] and rep["published"] != before
    ver = rep["published"]
    assert {h["batch"] for h in rep["advice"]["risk_hits"] if trip_risk in h["hit"]}
    o = V.load_version(con, ver)
    assert o[rec].status == "published" and "SFC:A" in o.out(rec, "bound_to") and o.out(rec, "acts_on")
    assert {s["onto_version"] for s in con.execute("SELECT onto_version FROM segment WHERE auto_or_manual='auto'")} == {ver}
    # §7.5 在线匹配：条件成立时用经验、幅度取中位数；风险经验按 proposed.* 命中
    ch = advice.select(o, "A", {"hv_level": "正常", "load_pct": 30.0})
    assert ch.kind == "experience" and ch.source.id == rec
    assert ch.params["feed_step"] == items[rec]["attrs"]["params"]["feed_step"]["median"]
    assert advice.select(o, "A", {"hv_level": "正常", "load_pct": 80.0}).kind == "rule"     # 超出负荷范围
    assert advice.select(o, "B", {"hv_level": "正常", "load_pct": 80.0}).kind == "rule"     # B 的经验未发布
    assert [r.id for r in advice.risk_hits(o, "A", {"hv_level": "正常"}, {"feed_step": 6.0})] == [trip_risk]
    assert not advice.risk_hits(o, "A", {"hv_level": "正常"}, {"feed_step": 1.5})
    # 驳回已发布经验 → 下一版本撤回
    X.set_status(con, rec, "rejected")
    rep2 = VAL.publish(con, d / "demo.db")
    o2 = V.load_version(con, rep2["published"])
    assert rec not in o2.objects and trip_risk in o2.objects
