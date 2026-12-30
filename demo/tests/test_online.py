"""Step 7: online navigation (开发说明 §9) — session, permit, constraint monitor,
suggestions with prediction and basis chain, execution recognition, autopilot, API / WebSocket."""
import json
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
    assert sn["status"]["kind"] in ("finished", "post") and sn["last_done"]["deviation"]["rows"]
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
    text = (src / "pages" / "Navigate.tsx").read_text(encoding="utf-8") + (src / "components" / "NavParts.tsx").read_text(encoding="utf-8")
    labels = [l.strip() for l in re.findall(r">([^<>]*)</button>", text)]
    assert labels and not [l for l in labels if "执行" in l]
    assert "外操确认" in labels and "已阅" in labels and "不采纳" in labels


# ---------------------------------------------------------------- 步骤 11（概要设计 v0.3 §3.3–3.4）
def test_navigate_f002_with_f001_as_affected(db):
    nav = NavSession("S1", furnace="F-002", db_path=db, persist=False, autopilot=True)
    assert nav.fid == "F-002" and nav.other == "F-001"
    devs = {d for t in nav.eng.needed_tags for d in nav.onto.out(t, "measures")}
    assert not [d for d in devs if d.startswith("F-001")], "F-002 会话不应读 F-001 的炉内信号"
    run(nav, until=lambda n: n.stage == "B")
    assert nav.stage == "B" and not nav.sim.trips
    cross = [r for r in nav.constraints if r["id"] == "CROSS-01"]
    assert cross and cross[0]["group"].startswith("裂解炉 F-001")
    with pytest.raises(KeyError):
        NavSession("S1", furnace="F-009", db_path=db, persist=False)


def test_qic_default_manual_and_conditions_identified(db):
    nav = NavSession("S1", db_path=db, persist=False)
    assert all(nav.sim.cmd[nav.sim.tm.hearth[h]["qic_mode"]] == 0 for h in nav.sim.cfg["hearths"])
    names = {c["name"]: c for c in nav.conditions}
    assert names["原料模式"]["value"] == "C2" and names["投料类型"]["value"] == "热备后"
    assert names["热值等级"]["value"] == "正常" and names["另一台炉 F-002"]["value"] == "运行"
    assert nav.builder.conditions["other_furnace"] == "运行"
    assert any(e["kind"] == "conditions" for e in nav.events)


def test_confidence_band_and_low_confidence(db):
    nav = run(NavSession("S1", db_path=db, persist=False, autopilot=True), until=lambda n: (n.current_suggestion or {}).get("kind") == "loop")
    s = nav.current_suggestion
    assert s["confidence"]["level"] == "ok"
    band = s["prediction"]["band"]["hearths"]["A"]["cot"]
    cot = s["prediction"]["hearths"]["A"]["cot"]
    assert all(lo <= c + 1e-6 and c <= hi + 1e-6 for lo, c, hi in zip(band[0], cot, band[1]))
    assert max(hi - lo for lo, hi in zip(*band)) > 0.1          # 区间有宽度（具体宽度随随机扰动）
    # 人为制造“模型误差大” → 下一轮只给规则建议、不显示预测
    nav.pred_checks += [{"round": "x", "cot_err": 9.0, "t": 0}] * 2
    reasons = nav.low_confidence()
    assert reasons and "预测误差" in reasons[0]
    sug = nav.builder.build(nav.runner.code, nav.sim.values, nav.constraints, 9, low_confidence=reasons)
    assert sug["prediction"] is None and sug["violations"] == [] and sug["confidence"]["level"] == "low"
    assert sug["actions"]


def test_prediction_check_on_actual_actions(db):
    nav = run(NavSession("S1", db_path=db, persist=False, autopilot=True), until=lambda n: len(n.pred_checks) >= 3)
    assert len(nav.pred_checks) >= 3 and all(0 <= x["cot_err"] < 5 for x in nav.pred_checks)


def test_post_check_phase(s1):
    nav, _ = s1
    assert nav.result == "completed" and nav.post
    while nav.post_active and nav.sim.t < 40000:
        nav.step(1)
    assert not nav.post_active and nav.post["all_ok"]
    ids = {a["id"]: a for a in nav.post["auto"]}
    assert ids["Q-AUTO"]["ok"]                                  # 自动演示在投后把 QIC 投自动
    kinds = [e["kind"] for e in nav.events]
    assert "post_start" in kinds and kinds[-1] == "post_end"
    sm = nav.summary
    assert set(sm["cot"]) == {"A", "B"} and sm["cot"]["A"]["range"] == [780, 800]
    assert sm["nox"]["max"] <= sm["nox"]["limit"] and sm["prediction_err"]["rounds"] >= 5


def test_post_manual_item_waits(db):
    nav = NavSession("S1", db_path=db, persist=False)
    nav._finish("completed")
    assert nav.post_active
    with pytest.raises(ValueError):
        nav.check_post("Q-SAMPLE")                               # 2 h 后才能勾选
    nav.check_post("Q-BYPASS")
    assert {m["id"]: m["ok"] for m in nav.post["manual"]}["Q-BYPASS"]
    with pytest.raises(KeyError):
        nav.check_post("NOPE")


# ---------------------------------------------------------------- 步骤 12（概要设计 v0.3 表 3-5、表 3-6、§3.3.5）
def test_new_constraints_and_furnace_limit(db):
    nav = NavSession("S1", db_path=db, persist=False)
    nav.step(2)
    ids = {r["id"] for r in nav.constraints}
    assert {"LIMIT-07", "LIMIT-08", "LIMIT-09", "LIMIT-10"} <= ids
    pilot = next(r for r in nav.constraints if r["id"] == "LIMIT-07")
    assert "不动作" in pilot["consequence"]                       # 横跨段温度 ≥ 650 ℃
    bfw = next(r for r in nav.constraints if r["id"] == "LIMIT-08")
    assert bfw["delay_s"] == 60 and bfw["level"] == "green"
    f2 = NavSession("S1", furnace="F-002", db_path=db, persist=False)
    f2.step(1)
    fg = [r for r in f2.constraints if r["id"] == "LIMIT-03"]
    assert {r["limit"] for r in fg} == {10} and "待核实" in fg[0]["limit_note"]
    assert {i["limit"] for i in f2.sim.cfg["interlocks"] if i["id"] == "LIMIT-03"} == {10.0}


def test_pilot_interlock_combined_with_crossover_and_first_out(db):
    nav = run(NavSession("S1", db_path=db, persist=False, autopilot=True), until=lambda n: n.stage == "A")
    nav.sim.m["pilot_p"]["base"] = 20.0                       # 常明线压力低于 30 kPa
    nav.step(5)
    assert not nav.sim.trips                                  # 横跨段温度 ≥ 650 ℃：不动作
    nav.sim.crossover = 600.0
    nav.sim.m["crossover"]["cot_offset"] = -200.0
    nav.step(5)
    assert nav.finished and nav.result == "aborted"
    assert nav.first_out["constraint"] == "LIMIT-07" and nav.first_out["interlock"] == "ILK-PILOT-LL"
    ab = next(e for e in nav.events if e["kind"] == "abort")
    assert "首出：常明线压力低低" in ab["text"]


def test_interlock_delay_shown_in_monitor(db):
    nav = run(NavSession("S1", db_path=db, persist=False, autopilot=True), until=lambda n: n.stage == "A")
    nav.sim.m["bfw"]["base"], nav.sim.m["bfw"]["per_q"], nav.sim.m["bfw"]["per_feed"] = 5000.0, 0.0, 0.0
    nav.sim.bfw = 5000.0
    nav.step(10)
    row = next(r for r in nav.constraints if r["id"] == "LIMIT-08")
    assert row["level"] == "red" and 8 <= row["delay_elapsed"] <= 10 and not nav.sim.trips
    nav.step(55)
    assert nav.sim.trips and nav.sim.trips[0].interlock == "LIMIT-08"


def test_bad_data_pauses_suggestions_and_degrades_criteria(db):
    nav = run(NavSession("S1", db_path=db, persist=False, autopilot=True),
              until=lambda n: (n.current_suggestion or {}).get("kind") == "loop")
    nav.set_autopilot(False)
    sid = nav.current_suggestion["id"]
    cot_a = nav.eng.eval("h.cot_avg", {"h": nav.eng.hearths[0]}).keys[0]
    nav.inject(cot_a, "bad")
    nav.step(2)
    assert nav.sug_paused == [cot_a] and nav.current_suggestion is None
    assert nav._sug(sid)["status"] == "suspended"
    deg = {d["id"]: d for d in nav.degraded_status()}
    assert deg["CRIT:steady"]["current"] and deg["CRIT:A:exit"]["current"]
    snap = nav.snapshot()
    assert snap["status"]["kind"] == "data_bad"
    json.dumps(snap, allow_nan=False)                          # 坏值（NaN）不能让接口 500
    nav.confirm_degraded("CRIT:steady")
    nav.step(1)
    assert nav.eng.results["CRIT:steady"].ok                  # 人工确认后按成立处理
    nav.step(60)
    assert nav.current_suggestion is None                     # 数据仍坏：建议仍暂停
    nav.inject(cot_a, None)
    nav.step(400)                                             # 恢复后稳态窗口重新计时
    kinds = [e["kind"] for e in nav.events]
    assert "suggestion_resumed" in kinds and "data_ok" in kinds and not nav.sug_paused
    assert (nav.current_suggestion or {}).get("kind") == "loop"


def test_frozen_redundant_transmitter_only_degrades_vote(db):
    nav = run(NavSession("S1", db_path=db, persist=False, autopilot=True), until=lambda n: n.stage == "A")
    tag = nav.eng.eval("h.fg_p", {"h": nav.eng.hearths[0]}).keys[0]
    nav.inject(tag, "frozen")
    nav.step(40)
    assert nav.data_bad.get(tag) == "断数" and not nav.sug_paused and not nav.eng.degraded
    row = next(r for r in nav.constraints if r["id"] == "LIMIT-03" and r["scope"].endswith("/A"))
    assert row["degraded"] and row["n_bad"] == 1 and row["level"] != "unknown"


def test_load_fallback_moves_back_to_block(db):
    nav = run(NavSession("S1", db_path=db, persist=False, autopilot=True), until=lambda n: n.stage == "B")
    n_a = len([s for s in nav.runner.segments if s.kind == "round" and s.parent == "A"])
    nav.set_autopilot(False)
    for h in nav.sim.cfg["hearths"]:
        nav.dcs_write(nav.sim.tm.hearth[h]["feed_sp"], 10.0)    # 负荷回到 50%
    run(nav, until=lambda n: n.stage == "A", max_s=nav.sim.t + 600)
    assert nav.stage == "A"
    fb = next(e for e in nav.events if e["kind"] == "fallback")
    assert fb["from"] == "B" and fb["to"] == "A" and "回到 A" in fb["text"]
    sfc = {s["code"]: s for s in nav.sfc_view()}
    assert sfc["B"]["status"] == "fallback" and sfc["A"]["status"] == "active"
    run(nav, until=lambda n: n.runner.round is not None, max_s=nav.sim.t + 1200, permit=False)
    nav.dcs_write(nav.sim.tm.hearth["A"]["feed_sp"], 11.0)
    nav.step(1)
    assert nav.runner.round is None or nav.runner.round.code == f"A#{n_a + 1}"   # 轮号接着往下编


def test_uncovered_state_gives_no_numeric_advice(db):
    nav = run(NavSession("S5", db_path=db, persist=False, autopilot=True),
              until=lambda n: (n.current_suggestion or {}).get("kind") == "loop")
    s = nav.current_suggestion
    assert s["coverage"]["status"] == "uncovered" and not s["actions"] and s["prediction"] is None
    assert "请人工判断" in s["coverage"]["text"] and "RULE-A" in s["coverage"]["text"]   # 测试库无历史批次 → 无案例
    assert any(e["kind"] == "no_advice" for e in nav.events)
    assert nav.snapshot()["status"]["kind"] == "no_advice"


def test_rule_conflict_and_feed_groups(db):
    import copy
    from backend.engine import advice
    from backend.ontology.model import Obj
    nav = run(NavSession("S1", db_path=db, persist=False, autopilot=True),
              until=lambda n: (n.current_suggestion or {}).get("kind") == "loop")
    nav.set_autopilot(False)
    s = nav.current_suggestion
    for hk in ("A", "B"):
        g = [x for x in s["feed_groups"] if x["hearth"] == hk]
        to = next(a["to"] for a in s["actions"] if a["role"] == "feed_sp" and a["hearth"] == hk)
        assert len(g) == 4 and abs(sum(x["target"] for x in g) - to) < 0.03
    assert len(s["feed_groups"]) == 8
    o = copy.deepcopy(nav.onto)
    r = o["RULE-A"]
    o.add(Obj("RULE-A2", "Rule", "RULE-A2", dict(r.attrs, params=dict(r.attrs["params"], feed_step=3.0))))
    o.rel("RULE-A2", "bound_to", "SFC:A")
    res = advice.resolve(o, "A", {"hv_value": 1.0, "hv_level": "正常", "load_pct": 20}, nav.eng)
    assert res.status == "conflict" and {x.id for x in res.rules} == {"RULE-A", "RULE-A2"}
    o2 = copy.deepcopy(nav.onto)                              # 动作相同的两条规则不算冲突
    o2.add(Obj("RULE-A2", "Rule", "RULE-A2", dict(r.attrs)))
    o2.rel("RULE-A2", "bound_to", "SFC:A")
    assert advice.resolve(o2, "A", {"hv_value": 1.0}, nav.eng).status == "ok"


def test_selection_reason_on_suggestion(db):
    """同时适用多条已发布经验：建议里带择优说明，第一轮不说“保持做法”，之后按本次做法选用时才说。"""
    import copy
    from backend.ontology.model import Obj
    nav = NavSession("S1", db_path=db, persist=False, autopilot=True)
    o = nav.onto = nav.builder.o = copy.deepcopy(nav.onto)

    def add(i, first, level):
        ob = Obj(i, "Experience", i, {"bind_to": "A", "level": level, "skeleton": first, "effect": {"batches": 3},
                                      "params": {"feed_step": {"median": 2.0}, "fuel_ratio": {"median": 2.5}, "fuel_delay_s": {"median": 60 if first[0] == "FEED_UP" else -60}}}, "published")
        o.add(ob)
        o.rel(i, "bound_to", "SFC:A")
    add("EXP-T1", ["FEED_UP", "FUEL_UP"], "推荐")
    loop = lambda n: (n.current_suggestion or {}).get("kind") == "loop"
    run(nav, until=loop)
    s = nav.current_suggestion
    assert s["generated_by"]["id"] == "EXP-T1" and s["selection"] is None                  # 只有一条：不加说明
    values, rows, k = nav.eng.cur, [], s["round_no"]
    add("EXP-T2", ["FUEL_UP", "FEED_UP"], "推荐")
    build = lambda: nav.builder.build("A", values, rows, k, ["test"])
    nav.builder.practice = None
    o["EXP-T2"].attrs["level"] = "可选"
    s = build()
    assert s["generated_by"]["id"] == "EXP-T1" and s["selection"]["by"] == "level" and s["selection"]["n"] == 2 and s["option"]["id"] == "EXP-T2"
    o["EXP-T1"].attrs["level"], o["EXP-T2"].attrs["level"] = "可选", "推荐"
    s = build()
    assert s["generated_by"]["id"] == "EXP-T1" and s["selection"]["by"] == "practice" and "先提量" in s["selection"]["text"]


def test_suggestion_void_after_unsteady_operation(db):
    """建议出来后稳态被打破时动手：不算一轮，旧建议作废，重新稳定后按当前值给新的；自动演示不会卡住。"""
    from types import SimpleNamespace
    nav = NavSession("S1", db_path=db, autopilot=True, persist=False)
    nav.set_autopilot(True, delay_s=5)
    loop = lambda n: bool(n.current_suggestion) and n.current_suggestion["kind"] == "loop"
    run(nav, until=loop)
    old, tick, k = nav.current_suggestion, nav.eng.tick, len(nav.ops)

    def shaky(*x):                                       # 动手那几秒稳态恰好不成立
        tick(*x)
        nav.eng.results["CRIT:steady"] = SimpleNamespace(ok=False, since=None)
    nav.eng.tick = shaky
    run(nav, until=lambda n: any(o["role"] == "pre_steady" for o in n.ops[k:]))
    nav.eng.tick = tick
    assert nav.runner.round is None and nav.current_suggestion is None and old["status"] == "expired"
    assert any(e["kind"] == "suggestion_void" for e in nav.events)
    run(nav, until=loop)
    new = nav.current_suggestion
    a = next(x for x in new["actions"] if x["symbol"] == "FEED_UP")
    assert new["id"] != old["id"] and a["from"] == pytest.approx(nav.sim.cmd[a["tags"][0]])
    t0 = nav.sim.t
    run(nav, until=lambda n: n.runner.round is not None)
    assert nav.sim.t - t0 < 60
