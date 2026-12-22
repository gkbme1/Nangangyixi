"""Step 13: parameter sets (标准 / 快速, 概要设计 v0.3 §2.1 投料用时 20～30 min)."""
import pytest

from backend.online.session import NavSession
from backend.ontology import versions as V
from backend.predictor.fopdt import online_config
from backend.profiles import Profile, listing, scale_tree
from backend.sim.config import load_sim_config
from backend.store import db as store
from tests.test_online import run


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    p = tmp_path_factory.mktemp("prof") / "demo.db"
    con = store.connect(p)
    V.publish(con, note="test")
    con.close()
    return p


def test_listing_and_standard_is_identity():
    names = [p["name"] for p in listing()]
    assert names[0] == "标准" and "快速" in names and next(p for p in listing() if p["default"])["name"] == "标准"
    std = Profile.get()
    assert std.time_scale == 1.0 and not std.fast
    assert std.scale("sim", load_sim_config()) == load_sim_config()
    assert std.scale("online", online_config()) == online_config()
    assert std.window(60) == 60
    with pytest.raises(KeyError):
        Profile.get("不存在")


def test_fast_scales_time_params_only():
    f = Profile.get("快速")
    k = f.time_scale
    assert 0.1 <= k <= 0.25
    s0, s1 = load_sim_config(), f.scale("sim", load_sim_config())
    m0, m1 = s0["model"], s1["model"]
    assert m1["cot"]["tau"] == pytest.approx(m0["cot"]["tau"] * k)
    assert m1["cot"]["dead_s"] == pytest.approx(m0["cot"]["dead_s"] * k)
    assert m1["header"]["tau"] == pytest.approx(m0["header"]["tau"] * k) and m1["feed_tau"] == pytest.approx(m0["feed_tau"] * k)
    assert m1["cot"]["gain"] == m0["cot"]["gain"] and m1["header"]["gain"] == m0["header"]["gain"]      # 增益不变
    assert m1["drum"]["per_rate"] == pytest.approx(m0["drum"]["per_rate"] * k)
    assert [i["delay_s"] for i in s1["interlocks"]] == [i["delay_s"] for i in s0["interlocks"]]       # SIS 延时不压缩
    o0, o1 = online_config(), f.scale("online", online_config())
    assert o1["predictor"]["horizon_s"] == pytest.approx(o0["predictor"]["horizon_s"] * k)
    assert o1["quality"]["stale_s"] == o0["quality"]["stale_s"]                                     # 断数判定不压缩
    p = f.scale_params({"feed_step": 1.5, "fuel_delay_s": 60.0, "wait_min": 2.0, "fuel_ratio": 2.4})
    assert p == {"feed_step": 1.5, "fuel_delay_s": pytest.approx(60 * k), "wait_min": pytest.approx(2 * k), "fuel_ratio": 2.4}
    assert f.window(60) >= f.min_window_s and f.window(120) <= 120
    assert scale_tree({"a": {"x": [10, 20]}}, {"time": ["a.x"]}, 0.5) == {"a": {"x": [5.0, 10.0]}}
    assert scale_tree({"a": {"b": {"tau": 4}, "c": {"tau": 8}}}, {"rate": ["a.*.tau"]}, 0.5) == {"a": {"b": {"tau": 8.0}, "c": {"tau": 16.0}}}


@pytest.mark.parametrize("scenario", ["S1", "S2"])
def test_fast_profile_completes_in_20_to_30_min(db, scenario):
    nav = run(NavSession(scenario, db_path=db, persist=False, autopilot=True, profile="快速"))
    assert nav.result == "completed" and not nav.sim.trips
    assert 18 <= nav.summary["total_min"] <= 32 and nav.summary["profile"] == "快速"
    loops = {s["code"]: len(s["rounds"]) for s in nav.sfc_view() if s["type"] == "LoopBlock"}
    assert all(n >= 1 for n in loops.values())
    assert nav.summary["prediction_err"]["mean"] < 2.0          # 预测与模拟器按同一比例压缩，仍然准
    assert not [e for e in nav.events if e["kind"] == "data_bad"]
    assert nav.snapshot()["profile"]["name"] == "快速"


def test_fast_engine_hold_and_suggestion_times(db):
    nav = run(NavSession("S1", db_path=db, persist=False, autopilot=True, profile="快速"),
              until=lambda n: (n.current_suggestion or {}).get("kind") == "loop")
    k = nav.profile.time_scale
    _, need = nav.eng.hold_progress("CRIT:steady")
    assert need == pytest.approx(90 * k)
    s = nav.current_suggestion
    std = s["generated_by"]["params"]
    used = s["generated_by"]["params_used"]
    assert used["fuel_delay_s"] == pytest.approx(std["fuel_delay_s"] * k) and used["feed_step"] == std["feed_step"]
    assert len(s["prediction"]["t"]) and s["prediction"]["t"][-1] <= 300 * k + 1
    std_nav = run(NavSession("S1", db_path=db, persist=False, autopilot=True),
                  until=lambda n: (n.current_suggestion or {}).get("kind") == "loop")
    assert std_nav.current_suggestion["generated_by"]["params_used"] is None
    assert std_nav.eng.hold_progress("CRIT:steady")[1] == 90
