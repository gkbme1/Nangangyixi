"""操作的作用范围（阶段级 / 单轮级 / 事件级）、触发条件、历史操作事实、11 项输出、在线提示。"""
import shutil

import pytest
from fastapi.testclient import TestClient

from backend.api import main as api_main
from backend.offline import recognize
from backend.offline import scope as SC
from backend.online.session import NavSession
from backend.store import timeseries

FIELDS = ["名称", "所属投料阶段", "作用范围", "适用工况", "触发条件", "操作动作", "执行频次", "操作后的参数响应", "历史批次验证情况", "适用限制", "专家确认状态"]


@pytest.fixture(scope="module")
def env(history_data, tmp_path_factory):
    d = tmp_path_factory.mktemp("scope")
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


def test_thresholds_group_batches_and_cover_every_operation():
    """界限取“做了”一侧的边缘；批次间对不上一个数时分组列出，不取平均。"""
    g = SC._cluster({"a": (1.98, 2.10), "b": (2.01, 2.20), "c": (1.55, 1.70)}, 0.0, "lt")
    assert [x["batches"] for x in g] == [["a", "b"], ["c"]]
    assert 2.01 <= g[0]["value"] <= 2.02 and 1.55 <= g[1]["value"] <= 1.56


def test_scopes_and_round_practice_without_damper(env):
    d = env.get("/api/experiences/ops").json()
    rows = {r["key"]: r for r in d["rows"]}
    assert rows["DAMPER:loop"]["scope"] == "事件级" and set(rows["DAMPER:loop"]["stages"]) == {"A", "B"}
    assert rows["SEC_OPEN:18"]["scope"] == "阶段级" and rows["FEED_UP:loop"]["scope"] == "单轮级"
    assert "火焰状态" in d["unrecorded"] and {g["id"] for g in d["groups"]} == {"global", "stage", "round", "event", "guard"}
    its = items(env)
    assert not any("DAMPER" in (i["attrs"].get("skeleton") or []) for i in its.values() if i["type"] == "Experience")
    assert its["OP-18-SEC_OPEN"]["op_scope"] == "阶段级" and its["EXP-A-N-1"]["op_scope"] == "单轮级"


def test_event_trigger_is_checked_per_batch(env):
    a = items(env)["OP-DAMPER"]
    r = env.get("/api/experiences/assess").json()
    op = r["OP-DAMPER"]["op"]
    assert a["status"] == "draft" and a["attrs"]["found"]["var"] == "o2" and "小于" in a["situation_text"]
    assert op["fit"]["did_ok"] >= 0.95 * op["fit"]["did"]
    assert len(op["groups"]) == 2 and any(q["key"] == "bounds" for q in r["OP-DAMPER"]["questions"])       # 两类操作习惯，不取平均
    assert not any(c["ok"] for c in op["compare"] if c["use"] == "progress")                              # 负荷、轮次只说明位置
    assert all([x["label"] for x in v["card"]] == FIELDS and all(x["text"] for x in v["card"]) for v in r.values())


def test_no_stable_trigger_stays_a_fact_until_expert_gives_one(env):
    i = items(env)["OP-FUEL_DOWN"]
    assert i["status"] == "fact" and i["attrs"]["trigger"] is None and "不能当作规则" in i["attrs"]["text"]
    url = "/api/experiences/OP-FUEL_DOWN"
    assert "历史操作事实" in env.post(url + "/status", json={"status": "confirmed"}).json()["detail"]
    sit = {"join": "and", "items": [{"q": "cot", "op": "gt", "value": 830, "scope": "any"}]}
    assert env.put(url, json={"situation": sit}).status_code == 200
    i = items(env)["OP-FUEL_DOWN"]
    assert i["status"] == "draft" and i["attrs"]["trigger_state"] == "专家给定" and "830" in i["attrs"]["text"]
    assert env.post("/api/experiences/extract").status_code == 200                                         # 重新提取不清掉专家给的条件
    assert items(env)["OP-FUEL_DOWN"]["attrs"]["trigger_state"] == "专家给定"
    env.put(url, json={"situation": None})
    assert items(env)["OP-FUEL_DOWN"]["status"] == "fact"
    assert env.put(url, json={"op_scope": "单轮级"}).status_code == 400


def test_expert_changes_scope(env):
    put = lambda k, v: env.put(f"/api/experiences/ops/{k}", json={"scope": v}).status_code
    assert put("FEED_UP:loop", "事件级") >= 400 and put("SEC_OPEN:18", "单轮级") >= 400 and put("XX:loop", "事件级") >= 400
    assert put("DS_ADJ:loop", "事件级") == 200
    env.post("/api/experiences/extract")
    its = items(env)
    assert "DS_ADJ" not in its["EXP-D-N-1"]["attrs"]["skeleton"] and its["OP-DS_ADJ"]["op_scope"] == "事件级"
    assert put("DS_ADJ:loop", None) == 200
    env.post("/api/experiences/extract")
    its = items(env)
    assert "DS_ADJ" in its["EXP-D-N-1"]["attrs"]["skeleton"] and "OP-DS_ADJ" not in its


def test_publish_replay_and_online_hint(env):
    def run(stop):
        nav = NavSession("S1", db_path=api_main.DB_PATH, autopilot=True, persist=False)
        while nav.sim.t < 5000 and not stop(nav):
            if nav.stage == "PREP" and nav.sim.mode == 1:
                ps = nav.permit_status()
                if all(a["ok"] for a in ps["auto"]) and not ps["entered"]:
                    for m in ps["manual"]:
                        nav.check_manual(m["id"], True)
                    nav.enter_main()
            nav.step(1)
        return nav
    nav = run(lambda n: n.op_hints)                                              # 没发布前用本体规则的默认界限
    assert nav.op_hints[0]["id"] == "RULE-A" and "假设" in nav.op_hints[0]["source"]
    for i in ("OP-DAMPER", "OP-18-SEC_OPEN", "EXP-A-N-1"):
        assert env.post(f"/api/experiences/{i}/status", json={"status": "confirmed"}).status_code == 200
    rep = env.post("/api/experiences/publish").json()
    o = {x["id"]: x for x in rep["advice"]["ops"]}["OP-DAMPER"]
    assert rep["published"] and o["covered"] >= 0.95 * o["ops"] and len(o["alone"]) < o["episodes"]
    detail = env.get("/api/ontology/object/SFC:B").json()["sfc"]
    assert "OP-DAMPER" in [x["id"] for x in detail["ops"]]                       # 绑定到每个发生阶段
    seen = {}
    nav = run(lambda n: [seen.setdefault(h["id"], h) for h in n.op_hints] and "OP-18-SEC_OPEN" in seen)
    assert seen["OP-DAMPER"]["scope"] == "事件级" and "氧含量" in seen["OP-DAMPER"]["now"] and seen["OP-18-SEC_OPEN"]["scope"] == "阶段级"
    assert not any("actions" in h for h in seen.values())
    assert not any(a["symbol"] == "DAMPER" for s in nav.suggestions for a in s["actions"])
    assert any(x["symbol"] == "DAMPER" for x in nav.ops)                          # 风门由操作员自己调
    assert 1 <= sum(e["kind"] == "op_hint" and e["hint"] == "OP-DAMPER" for e in nav.events) <= 8          # 不在界限附近反复提示
