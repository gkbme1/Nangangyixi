"""Step 6: experience extraction, confirmation, replay validation and publish (§8.5, §8.6, §6.7, §7.5)."""
import json
from datetime import datetime

import pytest

from backend.engine import advice
from backend.offline import experience as X
from backend.offline import recognize
from backend.offline import review as RV
from backend.offline import validate as VAL
from backend.ontology import versions as V


@pytest.fixture(scope="module")
def lib(history_data):
    d, con = history_data
    recognize.main(["--db", str(d / "demo.db")])
    con.execute("DELETE FROM onto_object WHERE version=?", (V.WORKING,))
    con.execute("DELETE FROM batch_review")
    con.commit()
    assert not [i for i in X.extract(con)["created"] if i.startswith("EXP")]   # 未确定用途时没有参考批次，不提经验
    RV.accept_prescreen(con, reviewer="test")
    for bid in RV.prescreen_all(con):
        if bid not in RV.usage_of(con):
            RV.set_review(con, bid, "reference", "已核实操作正常", reviewer="test")
    con.execute("DELETE FROM onto_object WHERE version=?", (V.WORKING,))
    con.commit()
    res = X.extract(con)
    return d, con, res, {i["id"]: i for i in X.list_items(con)}


def test_extract_skeleton_classes_and_layers(lib):
    _, con, res, items = lib
    a = [i for i in items.values() if i["type"] == "Experience" and i["attrs"]["bind_to"] == "A"]
    skel = {tuple(i["attrs"]["skeleton"][:2]) for i in a}
    assert ("FEED_UP", "FUEL_UP") in skel and ("FUEL_UP", "FEED_UP") in skel       # 两种做法
    rec = [i for i in a if i["attrs"]["level_suggested"] == "推荐"]
    assert rec and all(i["attrs"]["skeleton"][0] == "FEED_UP" for i in rec)
    assert any("另有" in i["attrs"]["text"] for i in rec)
    alt = next(i for i in a if i["attrs"]["level_suggested"] == "可选")
    assert all(i["attrs"]["level"] is None for i in a)                              # 级别由专家确认时给定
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
    a = next(i for i in items.values() if i["attrs"].get("bind_to") == "A" and i["attrs"].get("level_suggested") == "推荐")
    assert a["attrs"]["params"]["feed_step"]["p25"] > min(r["feed_step"] for r in tails)
    onto = V.load_version(con)
    rule_src = set(onto.out("RULE-A", "derived_from"))
    for i in items.values():
        if i["attrs"].get("bind_to") == "A":
            assert set(cfg["sources"]) | rule_src <= set(i["attrs"]["sources"])


def test_abnormal_rounds_excluded_and_turned_into_risks(lib):
    _, con, _, items = lib
    bad = {r["id"] for r in con.execute("SELECT id FROM batch WHERE result != 'normal'")}
    assert bad == {b for b, u in RV.usage_of(con).items() if u == "abnormal"}             # 初筛把返工 / 停车批次判为异常
    for i in items.values():
        if i["type"] == "Experience":
            assert not bad & {e["batch"] for e in i["attrs"]["evidence"]}
    risks = [i for i in items.values() if i["type"] == "RiskPattern"]
    assert {e["batch"] for r in risks for e in r["attrs"]["evidence"]} == bad
    assert all("proposed.feed_step >" in r["attrs"]["trigger"] for r in risks)
    assert all("专家核实原因" in r["attrs"]["message"] for r in risks)


def test_round_numbers_follow_the_published_formulas(lib):
    """“策略与机制”页写的单轮算法：从原始日志独立重算，与提取用的数字一致。"""
    _, con, _, _ = lib
    onto = V.load_version(con)
    rounds = X.all_rounds(con, onto)
    T = lambda x: datetime.fromisoformat(str(x))
    skip = {r[0] for r in con.execute("SELECT op_log_id FROM annotation WHERE label IN ('irrelevant', 'unsure')")}
    n = 0
    for b in sorted({r["batch"] for r in rounds})[:4]:
        rs = [r for r in rounds if r["batch"] == b]
        ops = [dict(o) for o in con.execute("SELECT * FROM op_log WHERE batch_id=? AND symbol IS NOT NULL ORDER BY ts, id", (b,)) if o["id"] not in skip]
        for r, nxt in zip(rs, rs[1:] + [None]):
            o = [x for x in ops if T(r["start_ts"]) <= T(x["ts"]) <= T(r["end_ts"])]
            seq = [x["symbol"] for x in o]
            assert r["skeleton"] == [s for i, s in enumerate(seq) if not i or seq[i - 1] != s]            # 相邻相同动作合并

            def net(*sym):
                by = {}
                for x in o:
                    if x["symbol"] in sym:
                        by[x["loop_ref"]] = by.get(x["loop_ref"], 0) + x["new_value"] - x["old_value"]
                return sum(by.values()) / len(by) if by else 0
            feed, fuel = net("FEED_UP", "FEED_DOWN"), net("FUEL_UP", "FUEL_DOWN") + net("COT_UP")
            assert r["feed_step"] == pytest.approx(feed, abs=0.006) and r["fuel_delta"] == pytest.approx(fuel, abs=0.006)
            if feed > 0.1:
                assert r["fuel_ratio"] == pytest.approx(fuel / feed, abs=0.006)
            first = lambda *sym: next((T(x["ts"]) for x in o if x["symbol"] in sym), None)
            f, q = first("FEED_UP"), first("FUEL_UP", "COT_UP")
            assert r["fuel_delay_s"] == ((q - f).total_seconds() if f and q else None)
            same = nxt and nxt["block"] == r["block"]
            assert r["wait_min"] == (pytest.approx((T(nxt["start_ts"]) - T(r["end_ts"])).total_seconds() / 60, abs=0.006) if same else None)
            n += 1
    assert n > 20


def test_risk_only_when_step_exceeds_every_normal_round(lib):
    """批量提取：问题轮的提量超过同阶段全部正常参考轮的最大提量，才生成风险。"""
    _, con, _, items = lib
    rounds = X.all_rounds(con, V.load_version(con))
    top = {}
    for r in rounds:
        if r["usage"] == "reference" and r["label"] not in ("over", "under") and r["core"]:
            top[r["block"]] = max(top.get(r["block"], 0), r["feed_up"])
    risks = [i["attrs"] for i in items.values() if i["type"] == "RiskPattern"]
    assert risks and all(a["observed"]["feed_step"] > top[a["bind_to"]] for a in risks)
    bad = X._bad_rounds(con, rounds, {"over", "under"})
    assert len(risks) == sum(1 for r, _ in bad if r["feed_up"] > top.get(r["block"], 1e9))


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
    rec = next(i for i, x in items.items() if x["attrs"].get("bind_to") == "A" and x["attrs"].get("level_suggested") == "推荐"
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
    ch = advice.select(o, "A", {"hv_level": "正常", "hv_value": 1.0, "load_pct": 30.0})
    assert ch.kind == "experience" and ch.source.id == rec
    assert ch.params["feed_step"] == items[rec]["attrs"]["params"]["feed_step"]["median"]
    assert advice.select(o, "A", {"hv_level": "正常", "hv_value": 1.0, "load_pct": 80.0}).kind == "rule"     # 超出负荷范围
    assert advice.select(o, "B", {"hv_level": "正常", "hv_value": 1.0, "load_pct": 80.0}).kind == "rule"     # B 的经验未发布
    assert advice.select(o, "A", {"hv_level": "低", "hv_value": 0.78, "load_pct": 30.0}) is None     # 超出规则与经验的已确认范围
    assert [r.id for r in advice.risk_hits(o, "A", {"hv_level": "正常"}, {"feed_step": 6.0})] == [trip_risk]
    assert not advice.risk_hits(o, "A", {"hv_level": "正常"}, {"feed_step": 1.5})
    # 驳回已发布经验 → 下一版本撤回
    X.set_status(con, rec, "rejected")
    rep2 = VAL.publish(con, d / "demo.db")
    o2 = V.load_version(con, rep2["published"])
    assert rec not in o2.objects and trip_risk in o2.objects


def test_batch_review_audit_and_exclusion(lib):
    """概要设计 v0.3 §3.2.3：初筛只给意见；异常 / 排除必须写原因；确定留痕；排除的批次不进经验。"""
    _, con, _, _ = lib
    pre = RV.prescreen_all(con)
    assert {p["suggest"] for p in pre.values()} <= {"reference", "abnormal", "pending"}
    bid = next(b for b, u in RV.usage_of(con).items() if u == "reference")
    with pytest.raises(ValueError):
        RV.set_review(con, bid, "excluded", "")
    row = RV.set_review(con, bid, "excluded", "DCS 数据缺失，经核实不可用", reviewer="张工")
    rv = RV.reviews(con)[bid]
    assert rv["reviewer"] == "张工" and rv["ts"] and rv["prescreen"]["suggest"] == pre[bid]["suggest"]
    X.extract(con)
    drafts = [i for i in X.list_items(con) if i["type"] == "Experience" and i["status"] == "draft"]
    assert drafts and all(bid not in {e["batch"] for e in i["attrs"]["evidence"]} for i in drafts)
    RV.set_review(con, bid, "reference", "恢复", reviewer="张工")
    X.extract(con)


def test_level_set_by_expert_and_rank(lib):
    """推荐级别由专家给定；在线候选按 推荐级别 → 匹配程度 → 样本批次数 排序，效果不参与。"""
    _, con, _, items = lib
    eid = next(i for i, x in items.items() if x["type"] == "Experience" and x["attrs"]["level_suggested"] == "推荐"
               and x["attrs"]["bind_to"] == "C")
    X.set_status(con, eid, "confirmed", level="可选")
    d = next(i for i in X.list_items(con) if i["id"] == eid)
    assert d["attrs"]["level"] == "可选" and "可选做法" in d["attrs"]["text"] and "推荐做法" not in d["attrs"]["text"]
    with pytest.raises(ValueError):
        X.update(con, eid, {"level": "必选"})
    X.set_status(con, eid, "draft")
    from backend.ontology.model import Obj
    mk = lambda i, lv, nb, sc, drop: Obj(i, "Experience", i, {"level": lv, "scope": sc,
                                                               "effect": {"batches": nb, "cot_drop_max": drop}})
    ctx = {"charge_type": "烧焦后", "hv_level": "正常"}
    a = mk("a", "可选", 9, {"charge_type": {"烧焦后": 3}}, 1.0)
    b = mk("b", "推荐", 2, {"charge_type": {"热备后": 2}}, 9.0)
    c = mk("c", "推荐", 3, {"charge_type": {"烧焦后": 1}}, 9.0)
    e = mk("e", "推荐", 8, {"charge_type": {"热备后": 8}}, 0.1)
    order = [o.id for o in sorted([a, b, c, e], key=lambda o: advice.rank_key(o, ctx))]
    assert order == ["c", "e", "b", "a"]


def test_practice_kept_and_option_line(lib):
    """概要设计 v0.3 §3.3.3：一次投料内保持同一做法；最多给一条可选做法并说明差异。"""
    from backend.ontology.model import Obj
    mk = lambda i, sk, lv, nb, fs: Obj(i, "Experience", i, {"level": lv, "scope": {}, "skeleton": sk,
                                                              "params": {"feed_step": {"median": fs}},
                                                              "effect": {"batches": nb}})
    a = mk("a", ["FEED_UP", "FUEL_UP"], "推荐", 6, 3.0)
    b = mk("b", ["FUEL_UP", "FEED_UP"], "推荐", 8, 2.0)
    ctx = {}
    assert sorted([a, b], key=lambda o: advice.rank_key(o, ctx))[0].id == "b"
    assert sorted([a, b], key=lambda o: advice.rank_key(o, ctx, prefer="FEED_UP"))[0].id == "a"   # 已用做法优先
    assert advice.practice(a) == "FEED_UP" and advice.practice(b) == "FUEL_UP"


def test_selection_reason_matches_rank_key():
    """择优说明：取第一名与第二名在排序依据上第一个不同的项；只有一条时不说明。"""
    from backend.online.suggest import selection
    from backend.ontology.model import Obj
    mk = lambda i, first="FEED_UP", lv="推荐", nb=5, hv="正常": Obj(i, "Experience", i, {
        "level": lv, "skeleton": [first], "scope": {"hv_level": {hv: 1}}, "effect": {"batches": nb}})
    ctx = {"hv_level": "正常"}

    def why(*es, prefer=None):
        c = sorted(es, key=lambda o: advice.rank_key(o, ctx, prefer))
        s = selection(c, ctx, prefer)
        return c[0].id, s["by"], s["text"]
    assert selection([], ctx, None) is None and selection([mk("a")], ctx, None) is None
    i, by, t = why(mk("a", lv="可选"), mk("b", "FUEL_UP", nb=9), prefer="FEED_UP")                 # 做法一致先于级别、批次数
    assert (i, by) == ("a", "practice") and t.startswith("同时适用 2 条已发布经验") and "保持本次做法（先提量）" in t
    assert why(mk("a", lv="可选", nb=9), mk("b", hv="低"))[:2] == ("b", "level")
    i, by, t = why(mk("a", hv="低", nb=9), mk("b"), mk("c", lv="可选"))
    assert (i, by) == ("b", "match") and "同时适用 3 条" in t and "100%；次选 a 为 0%" in t
    i, by, t = why(mk("a", nb=3), mk("b", nb=6))
    assert (i, by) == ("b", "batches") and "6 批；次选 a 为 3 批" in t
    assert why(mk("a"), mk("b"))[:2] == ("a", "id")
    assert why(mk("a", "FUEL_UP", nb=3), mk("b", "FUEL_UP"), prefer="FEED_UP")[:2] == ("b", "batches")      # 都不是本次做法：不说“保持”


def test_experience_confirmed_range_and_reference_cases(lib):
    """经验带已确认范围（证据热值 ± 余量）；参照案例从参考批次检索（概要设计 v0.3 §3.3.5）。"""
    import numpy as np
    from backend.online.cases import CaseLibrary
    from backend.predictor.fopdt import online_config
    from backend.ontology.loader import load_definitions
    from backend.engine import advice
    d, con, _, items = lib
    rec = next(i for i in items.values() if i["type"] == "Experience" and i["attrs"]["bind_to"] == "A"
               and i["attrs"]["level_suggested"] == "推荐")
    lo, hi = rec["attrs"]["range"]["hv_value"]
    assert lo < 0.9 < hi and lo > 0.78
    o = load_definitions()
    lib_ = CaseLibrary.get(d / "demo.db", o, online_config()["cases"])
    assert lib_.cases and {c["block"] for c in lib_.cases} >= {"A", "B", "C", "D"}
    c0 = next(c for c in lib_.cases if c["block"] == "A")
    now = {"load": c0["load"], "tags": dict(c0["tags"]), "cond": dict(c0["cond"]), "pre": c0["pre"]}
    hit = lib_.search("A", now)
    assert hit and hit[0]["batch"] == c0["batch"] and hit[0]["similarity"] > 0.95       # 同一片段最相似
    assert all(h["block"] == "A" for h in hit) and len(hit) <= 3
    far = lib_.search("A", {**now, "cond": {**now["cond"], "hv": 0.3}})
    assert not far or far[0]["similarity"] < hit[0]["similarity"]
    assert not lib_.search("A", {**now, "tags": {**now["tags"], "feed_type": "不存在的原料"}})
    assert CaseLibrary.get(d / "demo.db", o, online_config()["cases"]) is lib_            # 按库 + 本体版本缓存
    assert advice.in_range(type("E", (), {"attrs": rec["attrs"]})(), {"hv_value": 0.78}) is False
