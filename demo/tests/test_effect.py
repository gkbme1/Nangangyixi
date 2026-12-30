"""效果对比：先看底线，再按标准打分，最后按权重合计；标准由专家填，没填就不下结论。"""
import shutil

import pytest
from fastapi.testclient import TestClient

from backend.api import main as api_main
from backend.offline import effect as EF
from backend.offline import recognize
from backend.offline import setup as SU
from backend.store import timeseries

URL = "/api/effect-standards"


@pytest.fixture(scope="module")
def env(history_data, tmp_path_factory):
    d = tmp_path_factory.mktemp("effect_db")
    shutil.copy(history_data[0] / "demo.db", d / "demo.db")
    (d / "ts").symlink_to(history_data[0] / "ts")
    mp = pytest.MonkeyPatch()
    mp.setattr(timeseries, "TS_DIR", d / "ts")
    recognize.main(["--db", str(d / "demo.db")])
    mp.setattr(api_main, "DB_PATH", d / "demo.db")
    api_main._onto.cache_clear()
    c = TestClient(api_main.app)
    c.post("/api/batches/review/accept-prescreen")
    assert c.post("/api/experiences/extract").status_code == 200
    yield c
    api_main._onto.cache_clear()
    mp.undo()


@pytest.fixture(autouse=True)
def clean():
    EF.file().unlink(missing_ok=True)
    yield
    EF.file().unlink(missing_ok=True)


def S(good, bad, weight):
    return {"good": good, "bad": bad, "weight": weight}


def group(c, hv="正常"):
    return next(g for g in c.get("/api/stages/A/effect").json()["groups"] if g["hv"] == hv)


def test_without_standards_only_lists_values(env):
    d = env.get(URL).json()
    assert d["value"] == {} and d["blocks"] == ["A", "B", "C", "D"] and all(d["ranges"][b][m["id"]] for b in d["blocks"] for m in d["metrics"])
    g = group(env)
    assert g["verdict"] == "plain" and all(p["total"] is None and p["values"]["stage_min"] > 0 for p in g["practices"])


def test_floor_beats_any_score(env):
    """步子太大的一批用时短，但 COT 低于规程下限：单独列出，不打分。"""
    env.put(URL, json={"value": {"A": {"stage_min": S(1, 100, 1)}}})
    ps = group(env)["practices"]
    bad = [p for p in ps if p["broke"]]
    assert [p["batches"] for p in bad] == [["B-2024-12"]] and "低于规程下限 780 ℃" in bad[0]["broke"][0]["why"][0]
    assert bad[0]["total"] is None and all(p["total"] is not None for p in ps if p["state"] == "ok")
    assert all(p["total"] is None for p in ps if len(p["batches"]) < 2)
    d = env.get("/api/stages/D/effect").json()
    assert d["floor"] is None                                        # 升 COT 阶段没有这条规程下限，不拿别的阶段的来判


def test_scores_follow_standard_and_weight(env):
    r = env.put(URL, json={"value": {"A": {"cot_drop": S(2, 12, 3), "stage_min": S(30, 100, 1), "settle": S(None, None, None)}}}).json()
    assert set(r["value"]["A"]) == {"cot_drop", "stage_min"} and r["by"]
    g = group(env)
    ok = [p for p in g["practices"] if p["state"] == "ok"]
    assert len(ok) == 2 and ok[0]["total"] >= ok[1]["total"]
    for p in ok:
        c, t = (min(1, max(0, x)) * 100 for x in ((12 - p["values"]["cot_drop"]) / 10, (100 - p["values"]["stage_min"]) / 70))
        assert p["total"] == pytest.approx((c * 3 + t) / 4, abs=0.2)
    env.put(URL, json={"value": {"A": {"stage_min": S(30, 100, 1)}}})
    g = group(env)
    assert g["verdict"] == "best" and g["practices"][0]["mark"] == "best" and "用时更好" in g["text"]
    assert group(env, "低")["verdict"] == "few"


def test_close_call_is_left_to_expert():
    std = {"a": S(0, 1, 1), "b": S(0, 1, 1)}
    P = lambda a, b: {"scores": {"a": a, "b": b}}
    assert EF._lead(P(90, 50), P(50, 50), std) and EF._lead(P(100, 40), P(20, 60), std)
    assert not EF._lead(P(90, 40), P(40, 80), std) and not EF._lead(P(50, 50), P(50, 50), std)
    assert EF.score(5, S(0, 10, 1)) == 50 and EF.score(-1, S(0, 10, 1)) == 100 and EF.score(11, S(0, 10, 1)) == 0


def test_floor_batches_split_only_when_amount_differs():
    info = {b: {"broke": x} for b, x in (("a", []), ("b", []), ("c", ["停车"]))}
    assert EF._apart(["a", "b", "c"], {"a": 1, "b": 2, "c": 3}, info) == [["a", "b"], ["c"]]
    assert EF._apart(["a", "b", "c"], {"a": 1, "b": 3, "c": 2}, info) == [["a", "b", "c"]]


@pytest.mark.parametrize("bad,say", [(S(5, 2, 1), "小于"), (S(1, 5, 0), "大于 0"), (S(1, None, 1), "一起填"), (S(-1, 5, 1), "不合理")])
def test_bad_standards_are_refused(env, bad, say):
    r = env.put(URL, json={"value": {"A": {"cot_drop": bad}}})
    assert r.status_code == 400 and say in r.json()["detail"] and not EF.file().exists()
    assert env.put(URL, json={"value": {"X": {}}}).status_code == 400 and env.put(URL, json={"value": {"A": {"no": S(1, 2, 1)}}}).status_code == 400


def test_standards_do_not_touch_experiences_or_extraction(env):
    snap = lambda: [(i["id"], i["status"], i["attrs"].get("level_suggested"), i["attrs"].get("text")) for i in env.get("/api/experiences").json()["items"]]
    a, s = snap(), SU.stamp()
    env.put(URL, json={"value": {"A": {"stage_min": S(30, 100, 1)}}})
    group(env)
    assert snap() == a and SU.stamp() == s
    EF.file().write_text("value: [1]\n: :", encoding="utf-8")
    assert group(env)["verdict"] == "plain"
