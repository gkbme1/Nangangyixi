"""“当前情况”：条件组 ⇄ 表达式 ⇄ 文字；引擎逐秒跟踪持续时间；在线与历史片段判定一致；坏点不算符合。"""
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
    assert SI.split_head(SI.head(t) + "每炉膛提量 2 t/h。") == (SI.text(t) + ("" if SI.head(t)[-3] != " " else " "), "每炉膛提量 2 t/h。")
    assert SI.parse(SI.text(t)) == (t, [])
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
    ex = ["both(slope(h.cot_avg, 60) > 0)", "both(h.fg_p_vote > 0)", "load_pct > 0"]
    rng = np.random.default_rng(0)
    data = {t: 50 + rng.normal(size=70).cumsum() for t in sorted(set().union(*(e1.expr_tags(x) for x in ex)))}
    e1.prime(data, ex)
    e2.prime(data, [*ex, "hold(both(h.cot_avg > 0), 1)"])                        # 有 hold → 逐秒
    for q, b in (("slope(h.cot_avg, 60)", {"h": e1.hearths[0]}), ("h.fg_p_vote", {"h": e1.hearths[1]}), ("load_pct", {})):
        assert e1._val(e1.eval(q, b)) == pytest.approx(e2._val(e2.eval(q, b))), q


SW = {"q": "cot_swing", "op": "le", "value": 3, "scope": "both"}
LOAD = {"q": "load_pct", "op": "between", "value": [50, 70]}


@pytest.mark.parametrize("s", [
    "热值正常、负荷 50～70% 时，COT波动在3之内：每炉膛提量 3 t/h，约 84 s 后跟燃料。",
    "热值正常、负荷 50~70%、COT 波动在 3 ℃ 以内时：每炉膛提量 3 t/h，约 84 s 后跟燃料。",
    "热值正常，负荷50-70%，COT波动不超过3度：每炉膛提量 3 t/h，约 84 s 后跟燃料。",
    "热值正常、负荷 50～70% 时，COT 波动幅度小于等于 3，每炉膛提量 3 t/h，约 84 s 后跟燃料。",
])
def test_conditions_written_in_various_places(s):
    cond, act = SI.split_head(s)
    assert act == "每炉膛提量 3 t/h，约 84 s 后跟燃料。" and SI.parse(cond) == (G("and", HV, LOAD, SW), [])


def test_unknown_or_misplaced_conditions_are_reported_not_dropped():
    cond, act = SI.split_head("热值正常时，风很大：每炉膛提量 2 t/h。")
    assert SI.parse(cond) == (G("and", HV), ["风很大"]) and act.startswith("每炉膛")
    assert SI.split_head("热值正常时，每炉膛提量 2 t/h，再微调风门：完成。") == ("热值正常", "每炉膛提量 2 t/h，再微调风门：完成。")
    assert SI.split_head("单轮每炉膛提量超过 3 t/h 有风险：COT 下跌")[0] == ""
    assert SI.stray("每炉膛提量 2 t/h，COT 波动在 3 以内，约 60 s 后跟燃料") == ["COT 波动在 3 以内"]


def test_swing_is_max_minus_min_in_window():
    e = Engine(load_definitions())
    ex = "both(swing(h.cot_avg, 300) <= 3)"
    data = {t: np.full(400, 790.0) for t in e.expr_tags(ex)}
    for x in data.values():
        x[50] = 700.0                                                            # 窗口外的不算
        x[200] = 792.5
    e.prime(data, [ex])
    assert bool(e._val(e.eval(ex))) and e._val(e.eval("swing(h.cot_avg, 300)", {"h": e.hearths[0]})) == pytest.approx(2.5)


def test_upgrade_adds_new_quantities_to_kept_config(tmp_path, monkeypatch):
    from backend.offline import data as D
    (tmp_path / "offline.yaml").write_text("situation: {max_hold_s: 60, max_conditions: 5, max_depth: 2, quantities: {cot: {group: 炉膛, label: 出口温度, expr: h.cot_avg, per: hearth}}}", encoding="utf-8")
    monkeypatch.setattr(D, "OFFLINE_CFG", tmp_path / "offline.yaml")
    q = D.offline_config.__wrapped__()["situation"]
    assert q["quantities"]["cot"]["label"] == "出口温度" and "cot_swing" in q["quantities"] and q["max_hold_s"] == 60
