"""做法差异分析：批次等权、分组、碰巧的可能性、专家选用、按条件拆分、AI 解读（可选）。"""
import inspect
import json
import shutil

import numpy as np
import pytest

from backend.engine import advice
from backend.engine.expr import Engine
from backend.offline import differ as DF
from backend.offline import experience as X
from backend.offline import llm, recognize
from backend.offline import review as RV
from backend.offline import scope as SC
from backend.ontology import versions as V
from backend.store import db, timeseries


def rd(batch, no, step, core=("FEED_UP", "FUEL_UP"), last=False):
    return {"batch": batch, "no": no, "block": "A", "feed_step": step, "last_in_block": last, "core": core}


@pytest.fixture(scope="module")
def lib(history_data, tmp_path_factory):
    d = tmp_path_factory.mktemp("differ")
    shutil.copy(history_data[0] / "demo.db", d / "demo.db")
    (d / "ts").symlink_to(history_data[0] / "ts")
    mp = pytest.MonkeyPatch()
    mp.setattr(timeseries, "TS_DIR", d / "ts")
    recognize.main(["--db", str(d / "demo.db")])
    con = db.connect(d / "demo.db")
    con.execute("DELETE FROM onto_object WHERE version=?", (V.WORKING,))
    con.execute("DELETE FROM batch_review")
    con.commit()
    RV.accept_prescreen(con, reviewer="test")
    X.extract(con)
    onto = V.load_version(con)
    yield con, onto, X.all_rounds(con, onto)
    con.close()
    mp.undo()


item = lambda con, oid: next(i for i in X.list_items(con) if i["id"] == oid)


def test_each_batch_counts_once():
    rs = [rd("a", i, 1.0) for i in range(12)] + [rd("b", i, 2.0) for i in range(3)] + [rd("c", i, 2.2) for i in range(3)]
    assert np.median([r["feed_step"] for r in rs]) == 1.0                                # 按轮统计被小步批次带偏
    s = X.batch_stats(rs, "feed_step")
    assert (s["median"], s["n"], s["batches"]) == (2.0, 18, 3)


def test_amount_groups_split_at_largest_gap_only_when_far_apart():
    mk = lambda **v: [rd(b, i, x) for b, x in v.items() for i in range(3)]
    g = X.amount_groups(mk(a=3.0, b=2.5, c=2.5, d=1.5, e=1.0))
    assert [{r["batch"] for r in p} for p in g] == [{"a", "b", "c"}, {"d", "e"}]
    assert len(X.amount_groups(mk(a=2.5, b=2.0, c=2.2))) == 1
    tie = X.amount_groups(mk(a=3.0, b=1.0))
    assert tie[0][0]["batch"] == "b"                                                     # 批次一样多时先取小步


def test_chance_guards_against_small_samples():
    names = [f"b{i}" for i in range(12)]
    rng = np.random.default_rng(3)
    base = {b: {v: float(rng.normal()) for v in DF.cfg()["vars"] if v not in ("feed_type", "charge_type", "other_furnace")} | {
        "feed_type": "C2", "charge_type": "热备后", "other_furnace": "运行"} for b in names}
    for i, b in enumerate(names):
        base[b]["feed_p"] = 0.40 + 0.001 * i if i < 6 else 0.50 + 0.001 * i
    big = DF._judge(DF.AMOUNT, base, names[:6], names[6:], lambda *a: 1.0)
    assert big["verdict"] == DF.STABLE and big["compare"][0]["var"] == "feed_p" and big["compare"][0]["chance"] <= 0.05
    assert big["leaves"][0] == {"q": "feed_p", "op": "lt", "value": pytest.approx(0.456, abs=0.02), "scope": "both"} and big["leaves"][1]["op"] == "ge" and big["leaves"][1]["scope"] == "any"
    small = DF._judge(DF.AMOUNT, base, names[4:6], names[6:9], lambda *a: 1.0)
    assert small["compare"][0]["strength"] == 1 and small["verdict"] != DF.STABLE and small["leaves"] is None        # 同样完全分开，但批次少
    assert DF._judge(DF.AMOUNT, base, names[:1], names[6:], lambda *a: 1.0)["verdict"] == DF.FEW
    later = DF._judge(DF.AMOUNT, base, names[:6], names[6:], lambda *a: 0.3)
    assert later["verdict"] == DF.STABLE and later["leaves"] is None and "会变" in later["text"]       # 操作开始后就不成立的量不写成条件
    assert DF.compare(base, names[:6], names[6:]) and DF._judge(DF.AMOUNT, base, names[:6], names[6:], lambda *a: 1.0) == big


def test_state_is_taken_before_first_round(lib):
    con, onto, rs = lib
    seen = []
    old = DF.SI.Primer.at
    try:
        DF.SI.Primer.at = lambda self, r: (seen.append((r["batch"], r["no"])), old(self, r))[1]
        st = DF.states(onto, rs, "A")
    finally:
        DF.SI.Primer.at = old
    assert len(st) == 10 and {n for _, n in seen} == {1} and all(0.4 < s["feed_p"] < 0.7 for s in st.values())
    assert not {"feed_pv", "qic_op", "load_pct", "round_index"} & set(DF.cfg()["vars"])


def test_differences_are_reported_not_averaged(lib):
    con, onto, rs = lib
    i = item(con, "EXP-A-N-1")
    d = {x["kind"]: x for x in DF.analyse(onto, i, rs)}
    a = d["amount"]
    vals = [[b["value"] for b in g["batches"]] for g in a["groups"]]
    assert [len(v) for v in vals] == [4, 2] and min(vals[0]) > max(vals[1])
    m = i["attrs"]["params"]["feed_step"]["median"]
    assert min(vals[0]) <= m <= max(vals[0]) and "另 2 个批次为 1～1.5 t/h" in i["attrs"]["text"]
    assert a["verdict"] in (DF.NONE, DF.MAYBE) and d["order"]["verdict"] == DF.FEW and a["suggest"] is None
    with pytest.raises(ValueError):
        DF.split(con, onto, i, "amount", rs, "专家")


def test_choice_is_recorded_and_survives_reextraction(lib):
    con, onto, rs = lib
    old = item(con, "EXP-A-N-1")["attrs"]
    DF.choose(con, item(con, "EXP-A-N-1"), 1, rs, "张工")
    a = item(con, "EXP-A-N-1")["attrs"]
    p = a["params"]["feed_step"]
    assert p["median"] <= 1.5 and p["expert"] and p["by"] == "张工" and p["stat"]["median"] == old["params"]["feed_step"]["median"]
    assert "张工选用以上 2 个批次" in a["text"] and a["answers"]["spread:feed_step"]["by"] == "张工"
    X.extract(con)
    b = item(con, "EXP-A-N-1")["attrs"]
    assert b["params"] == a["params"] and b["text"] == a["text"] and b["chosen"] == a["chosen"]
    DF.choose(con, item(con, "EXP-A-N-1"), 0, rs, "张工")
    c = item(con, "EXP-A-N-1")["attrs"]
    assert c["params"]["feed_step"]["median"] == old["params"]["feed_step"]["median"] and "张工选用以上 4 个批次" in c["text"]
    X.update(con, "EXP-A-N-1", {"text": "手写的说明"})
    DF.choose(con, item(con, "EXP-A-N-1"), 1, rs, "张工")
    assert item(con, "EXP-A-N-1")["attrs"]["text"] == "手写的说明"                       # 手工改过的文字不覆盖
    with pytest.raises(ValueError):
        DF.choose(con, item(con, "EXP-C-N-1"), 1, rs, "张工")                             # 幅度一致的没有可选项


def test_stable_difference_splits_into_two_drafts(lib, monkeypatch):
    con, onto, rs = lib
    full = DF.cfg()                                                                      # 10 个批次、14 个变量时怎么分都到不了 5%，这里只比两个
    monkeypatch.setattr(DF, "cfg", lambda: {**full, "vars": ["hv_value", "charge_type"]})
    fuel = {e["batch"] for e in item(con, "EXP-A-P-2")["attrs"]["evidence"]}
    fake = [{**r, "charge_type": "烧焦后" if r["batch"] in fuel else "热备后"} for r in rs]           # 人为造一个真实的工况原因
    src = item(con, "EXP-A-P-2")
    d = next(x for x in DF.analyse(onto, src, fake) if x["kind"] == "order")
    assert d["verdict"] == DF.STABLE and d["suggest"] == ["投料类型烧焦后", "投料类型不是烧焦后"]
    ids = DF.split(con, onto, src, "order", fake, "张工")
    a, b = (item(con, i) for i in ids)
    assert a["attrs"]["skeleton"][0] == "FUEL_UP" and b["attrs"]["skeleton"][0] == "FEED_UP" and a["status"] == b["status"] == "draft"
    assert {e["batch"] for e in a["attrs"]["evidence"]} == fuel and a["attrs"]["split_from"] == "EXP-A-P-2"
    eng, ctx = Engine(onto), {"hv_level": "正常", "load_pct": 30.0}
    for ct, want in (("烧焦后", (True, False)), ("热备后", (False, True))):
        assert tuple(advice._cond(eng, x["attrs"]["conditions"], {**ctx, "charge_type": ct}, True) for x in (a, b)) == want
    assert item(con, "EXP-A-P-2") == src
    X.extract(con)
    assert {i["id"] for i in X.list_items(con)} >= set(ids)                              # 重新提取不清掉


def test_ai_reading_is_opt_in_and_sends_statistics_only(lib, monkeypatch):
    con, onto, rs = lib
    i = item(con, "EXP-B-N-1")
    d = next(x for x in DF.analyse(onto, i, rs) if x["kind"] == "amount")
    conf = {"enabled": True, "share_stats": False, "model": "m"}
    sent = []
    monkeypatch.setattr(llm, "config", lambda: conf)
    monkeypatch.setattr(llm, "chat", lambda s, u: (sent.append(u), json.dumps({"reading": "两组相差较大", "reasons": ["可能与余量有关，建议 9.87"], "questions": ["当时有无现场指令？", 5]}))[1])
    with pytest.raises(ValueError):
        DF.explain(onto, d, i)
    assert not sent and llm.DEFAULTS["share_stats"] is False
    conf["share_stats"] = True
    r = DF.explain(onto, d, i)
    assert r["unknown"] == ["9.87"] and r["questions"] == ["当时有无现场指令？"]
    assert not any(b["id"] in sent[0] for g in d["groups"] for b in g["batches"])
    assert set(json.loads(sent[0])) == {"step", "difference", "unit", "verdict", "text", "groups", "compare"}
    assert SC.cfg()["differ"]["vars"] and "llm" not in inspect.getsource(DF.analyse) + inspect.getsource(DF._judge)
