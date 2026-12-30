"""“当前情况”：条件组 ⇄ 表达式、条件组 → 文字；引擎逐秒跟踪持续时间；在线与历史片段判定一致；坏点不算符合。"""
import numpy as np
import pytest

from backend.engine import advice
from backend.engine.expr import Engine
from backend.offline import situation as SI
from backend.ontology import versions as V
from backend.ontology.loader import load_definitions

G = lambda join, *items: {"join": join, "items": list(items)}
HV = {"q": "hv_level", "op": "eq", "value": "正常"}
FG = {"q": "fg_p", "op": "lt", "value": {"limit": "低低联锁值", "offset": 30}, "scope": "any", "hold_s": 60}
COT = {"q": "cot", "op": "between", "value": [780, 800.5], "scope": "both"}


@pytest.mark.parametrize("t", [
    G("and", HV), G("or", HV, {"q": "round_index", "op": "le", "value": 2}), G("and", HV, FG, COT),
    G("and", {"q": "load_pct", "op": "between", "value": [0, 70]}, G("or", FG, G("and", COT, {"q": "cot_slope", "op": "gt", "value": -1.5, "scope": "both", "hold_s": 45}))),
    G("and", {"q": "feed_type", "op": "ne", "value": "C2C3"}, {"q": "other_furnace", "op": "eq", "value": "退料"},
      {"q": "o2", "op": "le", "value": {"limit": "规程上限", "offset": -0.5}, "hold_s": 90}, {"q": "hv_value", "op": "ge", "value": 0.95}),
])
def test_round_trip(t):
    assert SI.clean(t) == t and SI.tree(SI.expr(t)) == t
    SI.check_expr(load_definitions(), SI.expr(t))


def test_clean_problems_and_handwritten():
    assert SI.clean(G("and", G("or"), {"q": "nope"}, None)) is None
    assert SI.clean(G("and", {"q": ["x"]}, {"q": "cot", "op": {}, "value": {"limit": ["a"]}}))["items"][0]["value"] is None       # 乱写的不报错
    assert SI.clean(G("and", HV, G("and", COT))) == G("and", HV, COT)
    assert SI.problems(SI.clean(G("and", {"q": "cot", "op": "ge", "value": ""}))) and SI.problems(G("and", {**COT, "value": [800, 780]}))
    assert SI.problems(G("and", {"q": "p_feed_step", "op": "gt", "value": 2})) and not SI.problems(G("and", {"q": "p_feed_step", "op": "gt", "value": 2}), True)
    assert SI.tree("hv_level == '正常' and steady") is None                      # 手写的保持原文
    o = load_definitions()
    for bad in ("hv_level == '正常' or no_such > 1", "limit('NOPE') > 1", "__import__('os')", "v(h.nope) > 1"):
        with pytest.raises(ValueError):
            SI.check_expr(o, bad)


def onto_with(cond):
    o = load_definitions()
    V._add_experience(o, {"id": "EXP-T", "type": "Experience", "name": "t", "attrs": {
        "bind_to": "A", "conditions": cond, "params": {"feed_step": {"median": 2.0}}, "skeleton": ["FEED_UP"], "acts_on": ["feed"]}}, "published")
    return o


def values(eng, i, low_from):
    v = dict.fromkeys(eng.needed_tags, 1.0)
    for t in eng.expr_tags("h.fg_p_vote > 0"):
        v[t] = 30.0 if i >= low_from and "084A" in t else 90.0
    return v


def test_hold_tracked_online_same_as_history_and_bad_point():
    cond = SI.expr(G("and", HV, FG))
    o = onto_with(cond)
    eng, ctx = Engine(o), {"hv_level": "正常", "hv_value": 1.0}
    hit = lambda e: [x.id for x in advice.candidates(o, "A", ctx, e)] == ["EXP-T"]
    seen = {}
    for i in range(200):
        eng.tick(float(i), values(eng, i, 100))
        seen[i] = hit(eng) if i in (99, 130, 159, 160, 199) else None            # 平时不询问，持续时间也要照常累计
    assert [seen[i] for i in (99, 130, 159, 160, 199)] == [False, False, False, True, True]
    for end, want in ((159, False), (160, True)):
        h = Engine(o)
        n = range(end - SI._span(cond), end + 1)
        rows = [values(h, i, 100) for i in n]
        h.prime({t: np.array([r[t] for r in rows]) for t in h.expr_tags(cond, ("hv_level",))}, [cond])
        assert hit(h) is want
    tags = sorted(t for t in eng.expr_tags("h.fg_p_vote > 0") if "084A" in t)
    eng.bad = {tags[0]: "bad"}
    assert hit(eng)                                                              # 三取二只坏一路，仍可判定
    eng.bad = dict.fromkeys(tags, "bad")
    assert not hit(eng)


def test_extra_signals_collected_and_limit_follows_furnace():
    o = onto_with("furnace.draft < 0 and hv_level == '正常'")
    assert o.role("F-001", "draft") in Engine(o).needed_tags and o.role("F-001", "draft") not in Engine(load_definitions()).needed_tags
    assert o.role("F-002", "draft") in Engine(o, "F-002").needed_tags
    assert [Engine(o, f).eval("limit('LIMIT-03')") for f in ("F-001", "F-002")] == [12, 10]
    assert Engine(o).eval("limit('PROC-COT', 'high')") == 800


def test_prime_shortcut_equals_second_by_second():
    """没有持续时间时整段装入的捷径，与逐秒推演结果相同。"""
    o = load_definitions()
    e1, e2 = Engine(o), Engine(o)
    ex = ["both(slope(h.cot_avg, 60) > 0)", "both(h.fg_p_vote > 0)", "load_pct > 0", "both(swing(h.feed_p_vote, 60) > 0)", "both(slope(h.ds_ratio, 60) > 0)"]
    rng = np.random.default_rng(0)
    data = {t: 50 + rng.normal(size=70).cumsum() for t in sorted(set().union(*(e1.expr_tags(x) for x in ex)))}
    assert e1._whole(data, {"feed_p_vote", "ds_ratio"}, 70)                       # 派生量也走捷径
    e1.prime(data, ex)
    e2.prime(data, [*ex, "hold(both(h.cot_avg > 0), 1)"])                        # 有 hold → 逐秒
    for q, b in (("slope(h.cot_avg, 60)", {"h": e1.hearths[0]}), ("h.fg_p_vote", {"h": e1.hearths[1]}), ("load_pct", {}),
                 ("swing(h.feed_p_vote, 60)", {"h": e1.hearths[1]}), ("slope(h.ds_ratio, 60)", {"h": e1.hearths[0]})):
        assert e1._val(e1.eval(q, b)) == pytest.approx(e2._val(e2.eval(q, b))), q


def test_swing_is_max_minus_min_in_window():
    e = Engine(load_definitions())
    ex = "both(swing(h.cot_avg, 300) <= 3)"
    data = {t: np.full(400, 790.0) for t in e.expr_tags(ex)}
    for x in data.values():
        x[50] = 700.0                                                            # 窗口外的不算
        x[200] = 792.5
    e.prime(data, [ex])
    assert bool(e._val(e.eval(ex))) and e._val(e.eval("swing(h.cot_avg, 300)", {"h": e.hearths[0]})) == pytest.approx(2.5)


def test_swing_window_is_part_of_the_condition(monkeypatch):
    sw = {"q": "cot_swing", "op": "lt", "value": 3, "scope": "both"}
    w = lambda *a: SI.clean(G("and", {**sw, **({"window_s": a[0]} if a else {})}))
    assert w()["items"][0]["window_s"] == 300 and SI.expr(w()) == "both(swing(h.cot_avg, 300) < 3)"          # 没给用默认，旧经验含义不变
    t = w(600)
    assert SI.expr(t) == "both(swing(h.cot_avg, 600) < 3)" and SI.tree(SI.expr(t)) == t and SI.text(t) == "两炉膛前 10 分钟内 COT 波动 小于 3 ℃"
    assert SI.text(t, False) == "两炉膛 COT 波动 小于 3 ℃"                                                  # 认旧总结用
    assert SI.tree("not both(not 1 <= swing(h.cot_avg, 90) < 3)")["items"][0] == {**sw, "op": "between", "value": [1, 3], "scope": "any", "window_s": 90}
    assert SI.tree("both(swing(h.cot_avg, 5) < 3)") is None and SI.tree("both(std(h.fg_p_vote, 300) < 3)") is None
    assert "没有填" in SI.problems(w(None))[0] and "1～30 分钟" in SI.problems(w(10))[0] and SI.problems(w(1801)) and not SI.problems(w(1800))
    assert "window_s" not in SI.clean(G("and", {**COT, "window_s": 600}))["items"][0]
    c = {q["id"]: q["window_s"] for q in SI.catalog(load_definitions())["quantities"]}
    assert c["cot_swing"] == 300 and c["cot_slope"] is None
    old = {k: v for k, v in SI.cfg().items() if k != "window_s"}                                             # 旧现场配置没有范围这一项
    monkeypatch.setattr(SI, "cfg", lambda: old)
    assert SI.problems(w(1801)) and not SI.problems(w(600))

    e, ex = Engine(load_definitions()), ["both(swing(h.cot_avg, 300) < 3)", "both(swing(h.cot_avg, 600) < 3)", "both(swing(h.cot_avg, 900) < 3)"]
    data = {t: np.full(700, 790.0) for t in e.expr_tags(ex[0])}
    for x in data.values():
        x[200] = 796.0                                                                                       # 约 8 分钟前跳过一下
    e.prime(data, ex)
    assert [bool(e._val(e.eval(x))) for x in ex] == [True, False, False]
    assert np.isnan(e._val(e.eval("swing(h.cot_avg, 900)", {"h": e.hearths[0]})))                             # 数据不够长：算不出，不当作平稳


def test_upgrade_adds_new_quantities_to_kept_config(tmp_path, monkeypatch):
    from backend.offline import data as D
    (tmp_path / "offline.yaml").write_text("situation: {max_hold_s: 60, max_conditions: 5, max_depth: 2, quantities: {cot: {group: 炉膛, label: 出口温度, expr: h.cot_avg, per: hearth}}}", encoding="utf-8")
    monkeypatch.setattr(D, "OFFLINE_CFG", tmp_path / "offline.yaml")
    q = D.offline_config.__wrapped__()["situation"]
    assert q["quantities"]["cot"]["label"] == "出口温度" and "cot_swing" in q["quantities"] and q["max_hold_s"] == 60
