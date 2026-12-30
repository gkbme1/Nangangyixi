"""历史案例与经验分开、证据评估、动态判断型经验（跟踪、回放、在线提示）、工况场景。"""
import json
import math
import shutil

import pytest
from fastapi.testclient import TestClient

from backend.api import main as api_main
from backend.engine.dynamic import Tracker
from backend.offline import recognize
from backend.online.session import NavSession
from backend.store import db, timeseries


@pytest.fixture(scope="module")
def env(history_data, tmp_path_factory):
    d = tmp_path_factory.mktemp("evidence")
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


def items(c):
    return {i["id"]: i for i in c.get("/api/experiences").json()["items"]}


def test_tracker_follows_actions_and_ignores_noise():
    tr = Tracker(low_step=0.5)
    cot = lambda t: 800.0 if t < 10 else 790.0 if t < 30 else 789.8            # 轮前平稳；跌 10 ℃；之后 0.2 ℃ 是噪声
    act = {0: ["FEED_UP"], 30: ["FUEL_UP"]}
    at = {t: tr.tick(t, "A#1" if t >= 0 else None, act.get(t, []), {"A": cot(t)}) for t in range(-10, 51)}
    assert at[20]["first"] == "FEED_UP" and at[20]["feed_s"] == 20 and math.isnan(at[20]["fuel_s"]) and at[20]["drop"] == pytest.approx(10)
    assert at[50]["fuel_s"] == 20 and at[50]["low_s"] >= 35                    # 没有把噪声当成又创新低
    n = tr.tick(51, "A#2", ["FUEL_UP"], {"A": 800.0})                          # 新一轮重新计
    assert n["first"] == "FUEL_UP" and math.isnan(n["feed_s"]) and n["drop"] <= 0


def test_assess_classifies_conditions_and_flags_conflicts(env):
    a, its = env.get("/api/experiences/assess").json(), items(env)
    feed = a["EXP-A-N-1"]
    assert [x["q"] for x in feed["necessary"]] == ["hv_level", "load_pct"] and all(x["ok"] for x in feed["necessary"])
    assert {x["key"] for x in feed["auxiliary"]} >= {"feed_type", "charge_type", "other_furnace"}
    assert feed["conflicts"] and feed["credibility"] == "低" and any("相反" in q["text"] for q in feed["questions"])
    assert a["EXP-D-N-1"]["credibility"] == "中" and any("QIC 调整量" in w for w in a["EXP-D-N-1"]["why"])      # 批次够，但各批次幅度差约一倍
    assert a["RISK-A-001"]["credibility"] == "低"
    assert feed["response"]["stats"]["settle_min"]["n"] == feed["rounds"] == sum(len(e["rounds"]) for e in its["EXP-A-N-1"]["attrs"]["evidence"])
    q = next(x for x in feed["questions"] if x["key"].startswith("conflict"))
    assert env.post("/api/experiences/EXP-A-N-1/answer", json={"key": q["key"], "text": "优先先提量"}).status_code == 200
    again = env.get("/api/experiences/assess").json()["EXP-A-N-1"]
    assert next(x for x in again["questions"] if x["key"] == q["key"])["answer"]["text"] == "优先先提量" and again["open"] == feed["open"] - 1


def test_expert_value_keeps_statistics(env):
    old = items(env)["EXP-A-P-2"]["attrs"]["params"]["feed_step"]
    p = env.put("/api/experiences/EXP-A-P-2", json={"params": {"feed_step": {"median": 1.8}}}).json()["attrs"]["params"]["feed_step"]
    assert p["expert"] and p["by"] and p["median"] == 1.8 and p["stat"]["median"] == old["median"]


def test_legacy_single_round_draft_becomes_case(env):
    """旧版本单轮提取的草稿 EXP-…-1R-… 升级后转为历史案例，原内容保留。"""
    con = db.connect(api_main.DB_PATH)
    r = con.execute("SELECT data_json, version FROM onto_object WHERE id='EXP-B-N-1' AND status='draft'").fetchone()
    d = json.loads(r["data_json"])
    bid = d["attrs"]["evidence"][0]["batch"]
    d["id"] = f"EXP-B-1R-{bid}-1"
    d["attrs"] |= {"origin": "round", "evidence": [{"batch": bid, "rounds": [1]}], "text": "旧草稿"}
    con.execute("INSERT INTO onto_object (id, version, type, data_json, status) VALUES (?,?,'Experience',?,'draft')", (d["id"], r["version"], json.dumps(d, ensure_ascii=False)))
    con.commit()
    con.close()
    its = items(env)
    c = its[f"CASE-B-{bid}-1"]
    assert d["id"] not in its and c["type"] == "Case" and c["status"] == "case" and c["attrs"]["text"] == "旧草稿"


def test_judgements_replay_and_online_hint(env):
    its = items(env)
    lag = its["DYN-A-LAG-F"]["attrs"]
    assert lag["advice"] == "暂停" and lag["acts_on"] == [] and lag["bound"]["value"] >= lag["bound"]["stat"]["max"] and lag["bound"]["source"] == "历史最大值"
    d = env.put("/api/experiences/DYN-A-SETTLE-F", json={"bound": 9}).json()["attrs"]
    assert d["bound"]["source"] == "专家确认值" and "9 * 60" in d["trigger"] and d["bound"]["stat"]["max"] < 9
    for i in ("DYN-A-LAG-F", "DYN-A-SETTLE-F", "EXP-A-N-1"):
        assert env.post(f"/api/experiences/{i}/status", json={"status": "confirmed"}).status_code == 200
    rep = env.post("/api/experiences/publish").json()
    js = {j["id"]: j for j in rep["advice"]["judgements"]}
    assert rep["published"] and not js["DYN-A-LAG-F"]["reference"] and js["DYN-A-LAG-F"]["problem"]

    nav = NavSession("S1", db_path=api_main.DB_PATH, autopilot=True, persist=False)
    t1, first = None, None
    while nav.sim.t < 3000:
        if nav.stage == "PREP" and nav.sim.mode == 1:
            ps = nav.permit_status()
            if all(a["ok"] for a in ps["auto"]) and not ps["entered"]:
                for m in ps["manual"]:
                    nav.check_manual(m["id"], True)
                nav.enter_main()
        if t1 is None and nav.stage == "A" and nav.current_suggestion:
            nav.set_autopilot(False)                                             # 只提量，不跟燃料
            for x in ("FIC01000A.SP", "FIC01000B.SP"):
                nav.dcs_write(x, nav.sim.values[x] + 2)
            t1 = nav.sim.t
        nav.step(1)
        if first is None and nav.hints:
            first = nav.sim.t
            break
    assert t1 and lag["bound"]["value"] <= first - t1 <= lag["bound"]["value"] + 8
    h = nav.snapshot()["hints"][0]
    assert h["id"] == "DYN-A-LAG-F" and h["advice"] == "暂停" and "actions" not in h
    assert [e["hint"] for e in nav.events if e["kind"] == "dynamic_hint"] == ["DYN-A-LAG-F"]


def test_scenes_report_samples_and_gaps(env):
    d = env.get("/api/scenes").json()
    s = {x["id"]: x for x in d["scenes"]}
    assert s["S-L1"]["state"] == "有样本" and s["S-F3"]["state"] == "样本少" and s["S-P1"]["state"] == "数据不足" and not s["S-P1"]["items"]
    assert s["S-P2"]["state"] == s["S-D6"]["state"] == "定不出判据" and s["S-P2"]["pending"]
    assert {i["id"] for i in s["S-D1"]["items"]} >= {"DYN-A-LAG-F"} and all(i["type"] == "StateJudgement" for i in s["S-D1"]["items"])
    assert sum(c["rounds"] for c in d["combos"]) == d["counts"]["rounds"] and all(c["rounds"] for c in d["combos"])
    assert "模拟" in d["note"]
