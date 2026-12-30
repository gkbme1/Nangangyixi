"""提取设置：看哪些变量、看什么变化、统计哪些操作；保存后下一次提取生效，默认不变时结果与原来一样。"""
import shutil

import pytest
import yaml
from fastapi.testclient import TestClient

from backend import paths
from backend.api import main as api_main
from backend.offline import data as D
from backend.offline import differ as DF
from backend.offline import recognize
from backend.offline import scope as SC
from backend.offline import setup as SU
from backend.offline import situation as SI
from backend.ontology.loader import load_definitions
from backend.store import timeseries

URL = "/api/extract-setup"
KEYS = ("layer", "differ", "event", "ops_off", "swing_s")


@pytest.fixture(scope="module")
def env(history_data, tmp_path_factory):
    d = tmp_path_factory.mktemp("setup_db")
    shutil.copy(history_data[0] / "demo.db", d / "demo.db")
    (d / "ts").symlink_to(history_data[0] / "ts")
    mp = pytest.MonkeyPatch()
    mp.setattr(timeseries, "TS_DIR", d / "ts")
    recognize.main(["--db", str(d / "demo.db")])
    mp.setattr(api_main, "DB_PATH", d / "demo.db")
    api_main._onto.cache_clear()
    c = TestClient(api_main.app)
    c.post("/api/batches/review/accept-prescreen")
    yield c
    api_main._onto.cache_clear()
    mp.undo()


@pytest.fixture(autouse=True)
def clean():
    SU.reset()
    yield
    SU.reset()


def put(c, **ch):
    v = c.get(URL).json()["value"]
    return c.put(URL, json={**v, **ch})


def items(c):
    assert c.post("/api/experiences/extract").status_code == 200
    return {i["id"]: i for i in c.get("/api/experiences").json()["items"]}


def test_defaults_come_from_config_files_and_leave_no_file(env):
    d = env.get(URL).json()
    assert d["value"] == d["defaults"] and not d["changed"]
    assert d["value"]["layer"] == D.offline_config()["extract"]["scope_keys"] and d["value"]["differ"] == DF.cfg()["vars"]
    assert [f["name"] for f in d["forms"]] == ["越限", "波动", "突变"]
    assert set(d["value"]["event"]) >= {"o2", "feed_p", "cot", "cot_swing", "cot_slope"} and "o2_swing" not in d["value"]["event"]
    assert {o["id"] for o in d["ops"] if o["locked"]} == {"FEED_UP", "FUEL_UP", "COT_UP"}
    assert d["other"]["times"] > 0 and d["position"] == ["负荷", "本阶段轮次"] and d["guard"] == ["超高压蒸汽温度"]
    assert "进料量" in d["acted"] and "进料量" not in [r["label"] for r in d["signals"]]          # 操作的量不当工况
    assert put(env).json()["changed"] is False and not SU.file().exists()


def test_every_offered_change_can_be_computed_on_history(env):
    """页面上给出的每一项，历史数据都算得出来，也能写成条件再还原。"""
    from backend.offline import distill as DI
    con, o = api_main._con() if hasattr(api_main, "_con") else None, load_definitions()
    import sqlite3
    con = con or sqlite3.connect(api_main.DB_PATH)
    con.row_factory = sqlite3.Row
    r = DI.rounds(con, o)[8]
    qs = SI.quantities()
    ids = {v for x in SU.options()["watch"] for v in x["cells"].values()}
    sig = [("both(%s > 0)" if qs[k].get("per") else "%s > 0") % qs[k]["expr"] for k in ids]
    eng = SI.Engine(o)
    SI.Primer(eng, sig).at(r)
    for k in ids:
        assert all(isinstance(x, float) for x in SI._values(eng, qs[k], SI.context(r))), k
        t = SI.clean({"q": k, "op": "gt", "value": 1})
        assert SI.tree(SI.expr(t)) == t, k
    con.close()


def test_event_variables_take_effect_at_next_extraction(env):
    assert items(env)["OP-DAMPER"]["attrs"]["found"]["var"] == "o2"
    ev = env.get(URL).json()["value"]["event"]
    assert put(env, event=[v for v in ev if v != "o2"] + ["feed_p_swing"]).json()["changed"]
    a = items(env)["OP-DAMPER"]
    assert (a["attrs"]["found"] or {}).get("var") != "o2"
    op = env.get("/api/experiences/assess").json()["OP-DAMPER"]["op"]
    seen = {c["var"] for c in op["compare"]}
    assert "o2" not in seen and "feed_p_swing" in seen
    gs = {v["id"] for g in env.get("/api/experiences/ops").json()["groups"] for v in g["variables"]}
    assert "o2" not in gs and "feed_p_swing" in gs
    env.delete(URL)
    assert items(env)["OP-DAMPER"]["attrs"]["found"]["var"] == "o2"


def test_operation_left_out_is_not_extracted_and_leading_ones_stay(env):
    assert "OP-DAMPER" in items(env)
    assert put(env, ops_off=["DAMPER", "SEC_OPEN"]).status_code == 200
    its = items(env)
    assert "OP-DAMPER" not in its and "OP-18-SEC_OPEN" not in its and "EXP-A-N-1" in its
    assert not {"DAMPER", "SEC_OPEN"} & {r["symbol"] if "symbol" in r else r["key"].split(":")[0] for r in env.get("/api/experiences/ops").json()["rows"]}
    r = put(env, ops_off=["FEED_UP"])
    assert r.status_code == 400 and "主导动作" in r.json()["detail"]


def test_layers_follow_the_setting(env):
    base = {k for k, i in items(env).items() if i["type"] == "Experience"}
    assert "EXP-A-N-1" in base
    put(env, layer=[])
    its = {k: i for k, i in items(env).items() if i["type"] == "Experience" and i["status"] == "draft"}
    assert its and all(i["attrs"]["hv_level"] == "不分" for i in its.values())
    assert all("hv_level" not in i["attrs"]["conditions"] and "按提取设置" in i["attrs"]["text"] and i["attrs"]["range"]["hv_value"] for i in its.values())


def test_window_and_differ_variables(env):
    put(env, swing_s=600, differ=["hv_value", "feed_p_slope"])
    assert SI.quantities()["cot_swing"]["expr"] == "swing(h.cot_avg, 600)" and DF.cfg()["vars"] == ["hv_value", "feed_p_slope"]
    e = "both(swing(h.cot_avg, 300) < 2)"                                         # 已保存的条件仍按原来的时长
    assert SI.leaves(SI.tree(e))[0]["window_s"] == 300 and SI.expr(SI.tree(e)) == e
    assert env.get("/api/stages/A/brief").status_code == 200


@pytest.mark.parametrize("bad", [{"event": []}, {"differ": []}, {"event": ["no_such"]}, {"swing_s": 5}, {"swing_s": 9999}, {"layer": ["feed_p"]}, {"ops_off": ["X"]}])
def test_bad_choices_are_refused(env, bad):
    assert put(env, **bad).status_code == 400 and not SU.file().exists()


def test_damaged_file_falls_back_to_defaults(env):
    SU.file().write_text("layer: 3\nevent: [[1]]\nswing_s: x\n: :", encoding="utf-8")
    D.offline_config.cache_clear()
    d = env.get(URL).json()
    assert d["value"] == d["defaults"]


def test_factory_reset_also_resets_the_setup(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.ENV, str(tmp_path))
    paths.init(tmp_path)
    f = tmp_path / "config" / "extract.local.yaml"
    f.write_text(yaml.safe_dump({"layer": []}), encoding="utf-8")
    bak = paths.reset_config()
    assert not f.exists() and (bak / "config" / f.name).exists()


def test_saving_waits_for_running_analysis(env, monkeypatch):
    """统计到一半时改设置，会把新旧变量混在一起；保存要等它做完，等太久就请专家稍后再试。"""
    import threading
    import time
    go, seen = threading.Event(), []

    @SU.steady
    def job():
        seen.append(SU.stamp())
        go.wait(20)
        seen.append(SU.stamp())

    t = threading.Thread(target=job)
    t.start()
    while not seen:
        time.sleep(0.01)
    monkeypatch.setattr(SU, "WAIT_S", 0.2)
    r = put(env, layer=[])
    assert r.status_code == 400 and "稍后再试" in r.json()["detail"] and SU.stamp() is None
    monkeypatch.setattr(SU, "WAIT_S", 20)
    threading.Timer(0.3, go.set).start()
    assert put(env, layer=[]).status_code == 200
    t.join()
    assert seen == [None, None] and SU.stamp() is not None
