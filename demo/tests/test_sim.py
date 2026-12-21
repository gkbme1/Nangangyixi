import pytest

from backend.operator_bot.bot import OperatorBot, Style, run_batch
from backend.sim.config import build_tagmap, load_sim_config
from backend.sim.model import FurnaceSim, MODE_RUN, vote


def test_tagmap_from_template():
    tm = build_tagmap(load_sim_config())
    assert tm.hearth["A"]["feed_sp"] == "FIC01000A.SP"
    assert tm.hearth["B"]["fg_p"] == ["PZT01084BA", "PZT01084BB", "PZT01084BC"]
    assert tm.hearth["B"]["feed_p"] == ["PZT01040A", "PZT01040B", "PZT01040C"]
    assert tm.coil[7]["coil_ds"] == "FIC01047.PV"
    assert tm.furnace["trip_first"] == "FRIST_TRIP_NUM01"


def test_vote_two_out_of_three():
    assert vote([0.30, 0.34, 0.50], "low") == 0.34      # 两个越限 → 表决值越限
    assert vote([0.30, 0.40, 0.50], "low") == 0.40      # 一个越限 → 不动作


def test_hot_standby_is_steady():
    sim = FurnaceSim(record=False)
    for _ in range(300):
        sim.step()
    cot = sim.values[sim.tm.hearth["A"]["cot_avg"]]
    assert abs(cot - 790) < 3
    assert sim.alarms == [] and sim.trips == []


def _header_dip(base, step, qic_mode=1):
    sim = FurnaceSim(header_base=base, qic_mode=qic_mode, record=False, seed=1)
    tm = sim.tm
    sim.write(tm.furnace["mode"], MODE_RUN)
    for h in "AB":
        sim.write(tm.hearth[h]["feed_valve"], 1)
    for k in range(1, 6):
        for h in "AB":
            sim.write(tm.hearth[h]["feed_sp"], float(k))
        for _ in range(120):
            sim.step()
    for h in "AB":
        sim.write(tm.hearth[h]["feed_sp"], 5.0 + step)
    low = 9.0
    for _ in range(300):
        sim.step()
        low = min(low, sim.header_base + sim.header_dev)
    return low, sim


def test_header_pressure_calibration():
    low, sim = _header_dip(0.55, 2)               # 说明书校核：约降到 0.50
    assert 0.48 < low < 0.52 and not sim.trips
    low, sim = _header_dip(0.45, 6)               # 说明书校核：降到 0.35 以下
    assert low < 0.35


def test_feed_pressure_ll_consequence_depends_on_qic_mode():
    _, sim = _header_dip(0.45, 6, qic_mode=0)
    assert sim.trips[0].kind == "full" and sim.tripped and sim.first_out == 2
    _, sim = _header_dip(0.45, 6, qic_mode=1)
    assert sim.trips[0].kind == "partial" and not sim.tripped and sim.partial_tripped


def _batch(**kw):
    sim_kw = {k: kw.pop(k) for k in ("hv", "header_base", "qic_mode") if k in kw}
    sim = FurnaceSim(seed=3, **sim_kw)
    bot = OperatorBot(sim, Style(**kw), seed=3, standby_s=300, post_s=60)
    run_batch(sim, bot)
    return sim, bot


@pytest.fixture(scope="module")
def normal():
    return _batch()


def test_normal_batch_reaches_full_load(normal):
    sim, bot = normal
    assert bot.phase == "DONE" and not sim.trips
    load = sum(sim.values[sim.tm.hearth[h]["feed_pv"]] for h in "AB") / 40 * 100
    assert load > 99
    assert all(sim.lit(h) == 24 for h in "AB")
    assert len(sim.alarms) == 0


def test_segments_contiguous_and_ordered(normal):
    _, bot = normal
    main = [s for s in bot.segments if s.kind != "round"]
    assert [s.code for s in main] == ["PREP", "13", "A", "17", "18", "B", "19", "C", "D", "21"]
    for a, b in zip(main, main[1:]):
        assert a.end == pytest.approx(b.start)
    rounds = [s for s in bot.segments if s.kind == "round"]
    for r in rounds:
        blk = next(s for s in main if s.code == r.parent)
        assert blk.start <= r.start < r.end <= blk.end


def test_fuel_first_round_starts_with_fuel():
    sim, bot = _batch(strategy="fuel_first", fuel_delay=40)
    r1 = next(s for s in bot.segments if s.code == "A#1")
    first = next(e for e in sim.op_log if (e.ts - sim.start_ts).total_seconds() >= r1.start
                 and e.action in ("SP", "OP"))
    assert first.tag.startswith("QIC")
    assert bot.phase == "DONE"
