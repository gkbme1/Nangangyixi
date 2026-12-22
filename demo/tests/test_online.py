"""Step 7: online navigation (开发说明 §9) — session, permit, constraint monitor,
suggestions with prediction and basis chain, execution recognition, autopilot, API / WebSocket."""
import pytest
from fastapi.testclient import TestClient

from backend.online.session import NavSession
from backend.ontology import versions as V
from backend.predictor.fopdt import Predictor, online_config
from backend.sim.config import load_sim_config
from backend.store import db as store


@pytest.fixture(scope="module")
def db(tmp_path_factory):
    p = tmp_path_factory.mktemp("online") / "demo.db"
    con = store.connect(p)
    V.publish(con, note="test")
    con.close()
    return p


def run(nav: NavSession, until=None, permit=True, max_s=21600, hook=None):
    while not nav.finished and nav.sim.t < max_s:
        nav.step(1)
        if hook:
            hook(nav)
        if permit and nav.stage == "PREP" and nav.sim.mode == 1:
            ps = nav.permit_status()
            if all(a["ok"] for a in ps["auto"]) and not ps["entered"]:
                for m in ps["manual"]:
                    nav.check_manual(m["id"], True)
                nav.enter_main()
        if until and until(nav):
            break
    return nav


@pytest.fixture(scope="module")
def s1(db):
    seen = []

    def hook(nav):        # 记录每条循环块建议生成时的稳态状态
        s = nav.current_suggestion
        if s and s["kind"] == "loop" and (not seen or seen[-1][0] != s["id"]):
            seen.append((s["id"], nav.eng.results["CRIT:steady"].ok, nav.runner.round is None))

    nav = run(NavSession("S1", db_path=db, autopilot=True), hook=hook)
    return nav, seen


def test_s1_autopilot_runs_whole_sequence(s1):
    nav, _ = s1
    assert nav.result == "completed"
    order = [s["code"] for s in nav.sfc_view() if s["status"] == "done"]
    assert order == [o.split(":")[1] for o in nav.runner.seq]
    rounds = {s["code"]: len(s["rounds"]) for s in nav.sfc_view() if s["type"] == "LoopBlock"}
    assert all(n >= 1 for n in rounds.values()), rounds
    assert not nav.sim.trips
    un = [e for e in nav.events if e["kind"] == "unsteady_op"]
    assert un and all(e["stage"] == "A" for e in un)                    # 刚进入 A、稳态未成立时的燃料跟进


def test_suggestions_only_at_steady_and_execution_recognized(s1):
    nav, seen = s1
    assert seen and all(ok and between for _, ok, between in seen)      # 稳态成立、轮间才给建议
    loop = [s for s in nav.suggestions if s["kind"] == "loop"]
    done = [s for s in loop if s["status"] == "done"]
    assert len(done) == len(loop)                                       # 自动演示每条都被执行并识别
    for s in done:
        d = s["deviation"]
        assert s["round"] and d["order_ok"] and not d["missing"]
        assert all(abs(r["diff"]) < 1e-6 for r in d["rows"] if r["diff"] is not None)
    s = done[0]
    assert s["generated_by"]["id"] == "RULE-A" and s["generated_by"]["version"] == nav.version
    assert {a["symbol"] for a in s["actions"]} >= {"FEED_UP", "FUEL_UP"}
    assert all(a["tags"] for a in s["actions"])                          # 动作落到位号
    assert s["prediction"]["hearths"]["A"]["cot"] and "LIMIT-02" in s["checked_by"]


def test_basis_chain(s1):
    nav, _ = s1
    s = next(s for s in nav.suggestions if s["kind"] == "loop")
    tr = nav.trace(s["id"])
    assert tr["basis"]["id"] == "RULE-A" and tr["basis"]["sources"]
    c = next(c for c in tr["constraints"] if c["id"] == "LIMIT-02")
    assert c["interlock"] and c["interlock"][0]["sources"]


def test_summary(s1):
    nav, _ = s1
    sm = nav.summary
    assert sm["result"] == "completed" and sm["adoption_rate"] == 1.0
    assert [x["code"] for x in sm["steps"]][0] == "PREP" and sm["tightest_margins"]


def test_permit_gates_prep(db):
    nav = NavSession("S1", db_path=db, autopilot=True, persist=False)
    run(nav, permit=False, max_s=400)
    assert nav.stage == "PREP" and nav.sim.mode == 1                      # 条件满足但未“进入主流程”
    ps = nav.permit_status()
    assert all(a["ok"] for a in ps["auto"]) and not ps["all_ok"]
    with pytest.raises(ValueError):
        nav.enter_main()
    for m in ps["manual"]:
        nav.check_manual(m["id"], True)
    nav.enter_main()
    run(nav, max_s=nav.sim.t + 10)
    assert nav.stage != "PREP"


def test_s2_low_hv_predicts_cot_violation_with_alternative(db):
    nav = run(NavSession("S2", db_path=db, autopilot=True, persist=False), until=lambda n: str(n.stage) == "17")   # 块 A 内
    viol = [s for s in nav.suggestions if s.get("violations")]
    assert viol
    v = viol[0]["violations"][0]
    assert v["id"] == "PROC-COT" and v["value"] < v["bound"]
    alts = [s["alternative"] for s in viol if s.get("alternative")]
    assert alts and all("提高燃料跟进" in a["note"] for a in alts)
    assert any(not a["violations"] for a in alts)
    assert any(e["kind"] == "predicted_violation" for e in nav.events)


def test_s4_low_header_predicts_pressure_red_and_two_steps(db):
    nav = run(NavSession("S4", db_path=db, autopilot=True, persist=False))
    viol = [s for s in nav.suggestions if s.get("violations")]
    assert viol and any(v["id"] == "LIMIT-02" and v["level"] == "red" for v in viol[0]["violations"])
    alt = viol[0]["alternative"]
    assert "分两步" in alt["note"] and not alt["violations"]
    feeds = [a for a in alt["actions"] if a["symbol"] == "FEED_UP" and a["hearth"] == "A"]
    assert len(feeds) == 2 and feeds[1]["t_s"] - feeds[0]["t_s"] == online_config()["suggestion"]["two_step_gap_s"]
    assert not nav.sim.trips
    assert not [v for s in nav.suggestions for v in s.get("violations") or [] if v["kind"] == "cot_high"]   # 提量轮带 COT 漂移修正
    assert nav.result == "completed"            # 小步没打破稳态时，轮也能按“末次动作后稳态保持”结束


def test_step18_inferred_without_field_confirm(db):
    nav = NavSession("S1", db_path=db, autopilot=False, persist=False)
    nav.set_autopilot(True, confirm_field=False)
    run(nav, until=lambda n: str(n.stage) == "B")
    assert any(e["kind"] == "inferred" and e["stage"] == "18" for e in nav.events)
    assert not any(e["kind"] == "field_confirm" for e in nav.events)


def test_constraint_consequence_follows_qic_mode(db):
    nav = NavSession("S1", db_path=db, persist=False)
    for h in "AB":
        nav.dcs_write(f"QZY01081{h}", 1)
    nav.step(3)
    fg = lambda: {r["scope"]: r for r in nav.constraints if r["id"] == "LIMIT-02"}
    assert {r["consequence"] for r in fg().values()} == {"部分停车"}
    assert all(r["interlock"] and r["n_inputs"] == 3 for r in fg().values())
    nav.dcs_write("QZY01081A", 0)
    nav.step(2)
    assert {r["consequence"] for r in fg().values()} == {"全炉停车"}
    cross = [r for r in nav.constraints if r["id"] == "CROSS-01"]
    assert cross and cross[0]["group"].startswith("裂解炉 F-002")


def test_reject_then_manual_round(db):
    nav = run(NavSession("S1", db_path=db, persist=False, autopilot=True),
              until=lambda n: n.current_suggestion is not None and n.current_suggestion["kind"] == "loop")
    nav.set_autopilot(False)
    s = nav.current_suggestion
    nav.reject(s["id"], "压力余量不足")
    assert s["status"] == "rejected"
    nav.dcs_write("FIC01000A.SP", nav.sim.cmd["FIC01000A.SP"] + 1.0)     # 本轮第一下：开新轮
    nav.step(5)
    nav.dcs_write("FIC01000B.SP", nav.sim.cmd["FIC01000B.SP"] + 1.0)
    nav.step(2)
    kinds = [e["kind"] for e in nav.events]
    assert "suggestion_reject" in kinds
    rs = [e for e in nav.events if e["kind"] == "round_start"][-1]
    assert rs["suggestion"] is None                                        # 被拒绝的建议不与本轮关联
    assert nav.ops[-1]["role"] == "in_round" and nav.ops[-2]["role"] == "leading"


def test_deviation_when_operator_scales(db):
    nav = NavSession("S1", db_path=db, persist=False)
    nav.set_autopilot(True, scale=0.5)
    run(nav, until=lambda n: any(s.get("deviation") for s in n.suggestions))
    d = next(s["deviation"] for s in nav.suggestions if s.get("deviation"))
    feed = next(r for r in d["rows"] if r["symbol"] == "FEED_UP")
    assert feed["actual"] == pytest.approx(feed["suggested"] * 0.5, abs=0.05) and feed["diff"] < 0


def test_session_locks_ontology_version(db):
    nav = NavSession("S1", db_path=db, autopilot=True)
    v0 = nav.version
    con = store.connect(db)
    from backend.ontology.loader import load_definitions
    o = load_definitions()
    o.objects["RULE-A"].attrs["params"]["feed_step"] = 1.5
    v1, created = V.publish(con, o, note="mid-session")
    con.close()
    assert created and v1 != v0
    run(nav, until=lambda n: n.current_suggestion is not None and n.current_suggestion["kind"] == "loop")
    assert nav.version == v0 and nav.current_suggestion["feed_step"] == 2.0
    assert nav.current_suggestion["generated_by"]["version"] == v0


def test_predictor_is_perturbed_and_measured_only():
    m = load_sim_config()["model"]
    p = Predictor()
    assert p.cot_gain != m["cot"]["gain"] and p.cot_tau != m["cot"]["tau"] and p.h_gain != m["header"]["gain"]


def test_api_has_no_execute_and_websocket_pushes(db):
    import backend.api.main as M
    M.DB_PATH = db
    M._onto.cache_clear()
    c = TestClient(M.app)
    paths = list(c.get("/openapi.json").json()["paths"])
    nav_paths = [p for p in paths if p.startswith("/api/online")]
    assert nav_paths and not any(w in p for p in nav_paths for w in ("execute", "apply", "write"))
    assert {p.rsplit("/", 1)[-1] for p in nav_paths if "/suggestions/" in p} == {"ack", "reject", "trace"}
    r = c.post("/api/online/sessions", json={"scenario": "S1", "speed": 60, "autopilot": True}).json()
    sid = r["id"]
    with c.websocket_connect(f"/ws/nav/{sid}") as ws:
        m = ws.receive_json()
        assert m["full"] and m["stage"] == "PREP" and m["sfc"] and m["constraints"] and m["onto_version"] == r["onto_version"]
        m2 = ws.receive_json()
        assert m2["t"] > m["t"] and not m2["full"]
    tags = c.get(f"/api/dcs/{sid}/tags").json()
    assert any(t["tag"] == "FIC01000A.SP" and t["kind"] == "feed" for t in tags)
    assert c.post(f"/api/dcs/{sid}/write", json={"tag": "NOPE", "value": 1}).status_code == 400
    assert c.post(f"/api/online/sessions/{sid}/suggestions/999/reject", json={"reason": " "}).status_code == 400
    c.post(f"/api/online/sessions/{sid}/control", json={"action": "stop"})
    rec = c.get(f"/api/online/sessions/{sid}/record").json()
    assert rec["session"]["result"] == "stopped" and rec["events"]


def test_snapshot_fields_for_pages(s1):
    nav, _ = s1
    sn = nav.snapshot()
    assert sn["status"]["kind"] == "finished" and sn["last_done"]["deviation"]["rows"]
    assert sn["burners"] > 0 and all(r["bar_scale"] > 0 and r["input"] for r in sn["constraints"])
    n2 = NavSession("S1", persist=False)
    n2.step(2)
    assert n2.snapshot()["status"]["kind"] == "permit"


def test_dcs_tags_grouped_from_ontology(db):
    import backend.api.main as M
    M.DB_PATH = db
    c = TestClient(M.app)
    sid = c.post("/api/online/sessions", json={"scenario": "S1", "speed": 1}).json()["id"]
    tags = {t["tag"]: t for t in c.get(f"/api/dcs/{sid}/tags").json()}
    c.post(f"/api/online/sessions/{sid}/control", json={"action": "stop"})
    assert tags["XZSO_01010A"]["hearth"] == "A" and tags["XZSO_01010A"]["options"]
    assert tags["FIC01045.SP"]["hearth"] == "B" and tags["FIC01045.SP"]["coil"] == 5
    assert tags["FIC01000A.SP"]["pv"] == "FIC01000A.PV" and tags["FIC01000A.SP"]["step"] > 0
    assert tags["HZS01001"]["hearth"] is None and len(tags["HZS01001"]["options"]) == 3


def test_navigation_page_has_no_execute_button():
    import re
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "frontend" / "src"
    text = (src / "pages" / "Navigate.tsx").read_text() + (src / "components" / "NavParts.tsx").read_text()
    labels = [l.strip() for l in re.findall(r">([^<>]*)</button>", text)]
    assert labels and not [l for l in labels if "执行" in l]
    assert "外操确认" in labels and "已阅" in labels and "不采纳（原因）" in labels
