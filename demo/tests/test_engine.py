"""Step 4: expression engine, SFC runner, offline recognition (开发说明 §7, §8.1, §12)."""
import json

import pytest

from backend.engine.expr import Engine, ExprError
from backend.engine.sfc import SFCRunner, SymbolMapper
from backend.offline.recognize import compare, recognize_batch
from backend.ontology import versions as V
from backend.ontology.loader import load_definitions
from backend.operator_bot.bot import OperatorBot, Style, run_batch
from backend.sim.model import FurnaceSim


@pytest.fixture(scope="module")
def onto():
    return load_definitions()


def feed(eng, t, **vals):
    base = {tag: 0.0 for tag in eng.needed_tags}
    base.update(vals)
    return eng.tick(t, base)


def test_hold_since_is_start_of_condition(onto):
    eng = Engine(onto)
    for t in range(200):
        feed(eng, t)
    x = "FIC01000A.PV"
    seq = [0] * 10 + [5] * 50
    out = []
    for i, val in enumerate(seq):
        eng.t = 200 + i
        eng.cur[x] = val
        out.append(eng.eval("hold(v(h.feed_pv) > 1, 20)", {"h": "F-001/A"}, site="t"))
    assert not out[25] and out[30]                     # 第 210 s 开始成立，满 20 s 才为真
    assert out[30].since == 210 and out[-1].since == 210


def test_both_and_navigation(onto):
    eng = Engine(onto)
    vals = {"FIC01000A.PV": 10.0, "FIC01000B.PV": 6.0}
    feed(eng, 0, **vals)
    assert eng.eval("load_pct") is not None
    assert eng.cur["DER:load_pct@F-001"] == pytest.approx(40.0)
    assert not eng.eval("both(v(h.feed_pv) > 8)")
    assert eng.eval("both(v(h.feed_pv) > 5)")
    assert eng.eval("sum(furnace.hearths.feed_pv)") == pytest.approx(16.0)
    assert len(eng.eval("v(furnace.hearths.coils.coil_feed)")) == 8
    assert eng.eval("vote(h.fg_p, 'low')", {"h": "F-001/A"}) == 0.0


@pytest.mark.parametrize("bad", ["__import__('os')", "h.__class__", "open('x')", "[x for x in h]",
                                 "lambda: 1", "furnace.mode.real"])
def test_unsafe_or_invalid_expressions_rejected(onto, bad):
    eng = Engine(onto)
    feed(eng, 0)
    with pytest.raises((ExprError, KeyError, SyntaxError)):
        eng.eval(bad, {"h": "F-001/A"})


def test_symbol_mapping_from_ontology(onto):
    m = SymbolMapper(onto, "F-001")
    assert m.map("FIC01000A.SP", 2, 4, "A")[2] == "FEED_UP"
    assert m.map("FIC01000B.SP", 4, 2, "A")[2] == "FEED_DOWN"
    assert m.map("QIC01081A.OP", 30, 35, "A")[2] == "FUEL_UP"
    assert m.map("QIC01081A.OP", 30, 35, "D")[2] == "COT_UP"
    assert m.map("HV01082", 35, 38, "A")[:3] == ("HV01-B", "damper", "DAMPER")
    assert m.map("FIC01046.SP", 2880, 2000, None)[2] == "DS_ADJ"
    assert m.map("HZSO_01084A", 0, 1, None)[2] == "SEC_OPEN"
    assert m.map("LIC30021.SP", 40, 41, "A") == (None, None, None)      # 其他单元


# ---------------------------------------------------------------- 离线识别
@pytest.fixture(scope="module")
def recognized(history_data):
    d, con = history_data
    V.publish(con)
    o = V.load_version(con)
    out = {}
    pick = {}
    for b in con.execute("SELECT id, scenario_kind, style_json FROM batch ORDER BY start_ts"):
        key = (b["scenario_kind"], json.loads(b["style_json"])["strategy"])
        pick.setdefault(key, b["id"])
    for bid in pick.values():
        r = recognize_batch(con, bid, o, ts_dir=d / "ts")
        out[bid] = (r, compare(con, r))
    return out


def test_recognition_boundaries_within_60s(recognized):
    for bid, (r, c) in recognized.items():
        assert c["mean_dev_s"] is not None and c["mean_dev_s"] < 60, (bid, c)
        assert not c["missing"] and not c["extra"], (bid, c)


def test_rounds_for_both_strategies(recognized):
    strategies = set()
    for bid, (r, c) in recognized.items():
        assert c["rounds_rec"] == c["rounds_truth"]
        st = json.loads(r["batch"]["style_json"])["strategy"]
        if r["batch"]["result"] != "trip":
            assert r["strategy"] == st, bid                  # 自动识别出“先提量 / 先提燃料”
            strategies.add(st)
    assert strategies == {"feed_first", "fuel_first"}


def test_trip_batch_aborts(recognized):
    trip = [r for r, c in recognized.values() if r["batch"]["result"] == "trip"]
    assert trip and trip[0]["aborted"]
    assert any(e["kind"] == "abort" for e in trip[0]["events"])


def test_segments_reference_ontology_version(recognized):
    for r, _ in recognized.values():
        assert r["onto_version"]
        assert all(s["instance_of"].startswith("SFC:") for s in r["segments"])


# ---------------------------------------------------------------- 在线用法（同一引擎）
def test_same_engine_runs_live_against_simulator(onto):
    """在线：每秒把模拟器当前值和新日志喂给同一个 Engine + SFCRunner，结果与真值一致。"""
    sim = FurnaceSim(seed=5)
    bot = OperatorBot(sim, Style(strategy="fuel_first", fuel_delay=40), seed=5, standby_s=300, post_s=0)
    eng = Engine(onto)
    run = SFCRunner(eng)
    n_logs = 0
    started = False
    while not bot.finished and sim.t < 6 * 3600:
        sim.step()
        bot.tick()
        t = sim.t
        new = sim.op_log[n_logs:]
        n_logs = len(sim.op_log)
        # 在线看不到现场日志（§4.4）；外操确认以按钮形式到达，这里用最后一支喷枪点燃时刻模拟
        if not started and any(e.tag == sim.tm.furnace["mode"] for e in new):
            run.start(t)
            started = True
        if started:
            for e in new:
                if e.source != "现场":
                    run.on_op(t, e.tag, e.old_value, e.new_value)
            if bot.phase in ("B",) and "EXT-01" not in eng.runtime["confirmed"] and bot.last_lit_t:
                run.confirm("EXT-01", bot.last_lit_t)
        eng.tick(t, sim.values)
        if started:
            run.tick()
    truth = {(s.kind, s.code): s for s in bot.segments}
    rec = {(s.kind, s.code): s for s in run.segments}
    assert set(truth) == set(rec)
    for k in truth:
        if k == ("step", "PREP"):
            continue
        assert abs(rec[k].start - truth[k].start) <= 2, k
        assert abs(rec[k].end - truth[k].end) <= 5, k
