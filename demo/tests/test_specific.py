"""适用条件的包含关系与排序：更具体的优先，但排在做法一致、推荐级别之后；比不出来不猜。"""
import itertools
import random

import numpy as np
import pytest

from backend.engine import advice
from backend.engine.expr import Engine
from backend.engine.specific import implies, narrower
from backend.offline import situation as SI
from backend.online.suggest import selection
from backend.ontology.loader import load_definitions
from backend.ontology.model import Obj

G = "hv_level == '正常' and 0 <= load_pct < 70"
SW = "both(swing(h.cot_avg, 300) < 3)"


@pytest.fixture(scope="module")
def eng():
    return Engine(load_definitions())


@pytest.mark.parametrize("b,a", [
    (f"{G} and {SW}", G), ("20 <= load_pct < 40", "0 <= load_pct < 70"), ("load_pct >= 20 and load_pct < 40", "0 <= load_pct < 70"),
    ("both(swing(h.cot_avg, 300) < 3)", "both(swing(h.cot_avg, 300) < 5)"), ("both(swing(h.cot_avg, 600) < 3)", "both(swing(h.cot_avg, 300) < 3)"),
    ("both(h.cot_avg > 790)", "not both(not h.cot_avg > 790)"), ("hold(both(h.cot_avg > 790), 60)", "both(h.cot_avg > 790)"),
    ("hv_level == '低'", "hv_level == '低' or hv_level == '高'"), ("hv_level == '低'", "hv_level != '正常'"), (G, None), (G, ""),
    ("load_pct < 70", "load_pct <= 70"), ("both(h.cot_avg >= limit('PROC-COT', 'low') + 10)", "both(h.cot_avg >= limit('PROC-COT', 'low') + 5)"),
    ("(hv_level == '低' or hv_level == '高') and load_pct < 30", "load_pct < 70"), ("both(785 <= h.cot_avg < 795)", "both(h.cot_avg >= 780)"),
])
def test_narrower(eng, b, a):
    assert narrower(b, a, eng) and not narrower(a, b, eng)


@pytest.mark.parametrize("b,a", [
    (G, "0 <= load_pct < 70 and hv_level == '正常'"), ("0 <= load_pct < 50", "30 <= load_pct < 70"), ("load_pct < 30", "hv_level == '正常'"),
    ("both(swing(h.cot_avg, 300) < 3)", "both(swing(h.cot_avg, 600) < 5)"), ("both(swing(h.cot_avg, 600) > 3)", "both(swing(h.cot_avg, 300) > 3)"),
    ("both(slope(h.cot_avg, 60) < 1)", "both(slope(h.cot_avg, 120) < 2)"), ("not both(not h.cot_avg > 795)", "both(h.cot_avg > 790)"),
    ("abs(load_pct - 30) < 5", "load_pct < 70"), ("load_pct <", "load_pct < 70"), (None, None),
])
def test_undecided_is_not_guessed(eng, b, a):
    assert not narrower(b, a, eng) and not narrower(a, b, eng)


def test_implication_never_wrong(eng):
    """随机条件组逐一代入各种工况：说了“包含”的，绝不能有反例。"""
    rnd, hv = random.Random(3), ["低", "正常", "高"]

    def leaf():
        k = rnd.randrange(4)
        if k == 0:
            return f"hv_level {rnd.choice(['==', '!='])} '{rnd.choice(hv)}'"
        q = rnd.choice(["load_pct", "round_index"])
        if k == 1:
            a, b = sorted(rnd.sample(range(5), 2))
            return f"{a} <= {q} < {b}"
        return f"{q} {rnd.choice(['<', '<=', '>', '>='])} {rnd.randrange(5)}"

    def cond():
        p = [leaf() if rnd.random() < .7 else f"({leaf()} or {leaf()})" for _ in range(rnd.randint(1, 3))]
        return f" {rnd.choice(['and', 'and', 'or'])} ".join(p)
    pts = [{"hv_level": h, "load_pct": x / 2, "round_index": y / 2} for h, x, y in itertools.product(hv, range(-1, 10), range(-1, 10))]
    n = 0
    for _ in range(3000):
        b, a = cond(), cond()
        if implies(b, a):
            n += 1
            fb, fa = compile(b, "b", "eval"), compile(a, "a", "eval")
            assert not [p for p in pts if eval(fb, {}, p) and not eval(fa, {}, p)], (b, a)
    assert n > 100


def mk(i, cond, lv="推荐", nb=5, first="FEED_UP", step=2.0):
    return Obj(i, "Experience", i, {"conditions": cond, "level": lv, "skeleton": [first], "scope": {"hv_level": {"正常": 1}},
                                     "effect": {"batches": nb}, "params": {"feed_step": {"median": step}}}, "published")


def pick(*es, swing=1.5, prefer=None):
    o = load_definitions()
    for e in es:
        o.add(e)
        o.rel(e.id, "bound_to", "SFC:A")
    e = Engine(o)
    data = {t: np.full(400, 790.0) for t in e.expr_tags(SW)}
    for x in data.values():
        x[350] += swing
    e.prime(data, [SW])
    ctx = {"hv_level": "正常", "load_pct": 30.0}
    c = advice.candidates(o, "A", ctx, e, prefer)
    return [x.id for x in c], selection(c, ctx, prefer, e)


def test_specific_beats_general_with_more_batches():
    a, b = mk("a", G, nb=7, step=1.5), mk("b", f"{G} and {SW}", nb=2)
    ids, s = pick(a, b)
    assert ids == ["b", "a"] and s["by"] == "specific" and "比 a 多限定：两炉膛前 5 分钟内 COT 波动 小于 3 ℃" in s["text"]
    assert "只有 2 批支撑（a 有 7 批）" in s["note"] and "每轮提量 1.5 t/h/炉膛（本条 2）" in s["note"]
    assert pick(a, b, swing=8) == (["a"], None)                                             # 波动大：特化经验不适用
    ids, s = pick(mk("a", G, nb=7), mk("b", f"{G} and {SW}", lv="可选", nb=2))
    assert ids == ["a", "b"] and s["by"] == "level" and s["note"] is None                    # 专家级别仍在前
    ids, s = pick(mk("a", G, nb=7), mk("b", f"{G} and {SW}", nb=2, first="FUEL_UP"), prefer="FEED_UP")
    assert ids == ["a", "b"] and s["by"] == "practice"                                      # 做法一致仍在最前


def test_incomparable_fall_back_and_order_is_consistent():
    es = [mk("a", G, nb=7), mk("b", f"{G} and {SW}", nb=2), mk("c", "0 <= load_pct < 40", nb=5)]          # c 与 a、b 互不包含
    for p in itertools.permutations(es):
        ids, s = pick(*[mk(e.id, e.attrs["conditions"], nb=e.attrs["effect"]["batches"]) for e in p])
        assert ids == ["c", "b", "a"] and s["by"] == "batches"                                  # b 一定在 a 前；c 与 b 比批次数
    assert pick(mk("a", G, nb=7), mk("b", G, nb=2))[1]["by"] == "batches"


def test_library_conditions_round_trip_are_comparable(eng):
    """页面条件组存成的表达式都能比较，不会落到“认不得”。"""
    lim = {"q": "cot", "op": "ge", "value": {"limit": "规程下限", "offset": 5}, "scope": "both", "hold_s": 60}
    base = {"join": "and", "items": [{"q": "load_pct", "op": "between", "value": [0, 70]}]}
    more = {"join": "and", "items": [*base["items"], lim]}
    assert narrower(SI.expr(more), SI.expr(base), eng)
    tight = {"join": "and", "items": [*base["items"], {**lim, "value": {"limit": "规程下限", "offset": 8}, "hold_s": 120}]}
    assert narrower(SI.expr(tight), SI.expr(more), eng)
