"""Step 5: offline API (§8.2–8.4) — overview, detail, log window, annotations, boundary edits, compare."""
import pytest
from fastapi.testclient import TestClient

from backend.api import main as api_main
from backend.offline import recognize
from backend.store import timeseries


@pytest.fixture(scope="module")
def client(history_data):
    d, con = history_data
    recognize.main(["--db", str(d / "demo.db")])          # 识别全部批次写库
    mp = pytest.MonkeyPatch()
    mp.setattr(api_main, "DB_PATH", d / "demo.db")
    mp.setattr(timeseries, "TS_DIR", d / "ts")
    api_main._onto.cache_clear()
    yield TestClient(api_main.app)
    api_main._onto.cache_clear()
    mp.undo()


def test_overview(client):
    rows = client.get("/api/batches").json()
    assert len(rows) == 12
    assert {r["result"] for r in rows} == {"normal", "abnormal", "trip"}
    assert {r["strategy"] for r in rows} == {"feed_first", "fuel_first"}
    assert all(r["segments"] and r["rounds"] for r in rows)


def test_detail_trend_and_related_logs(client):
    bid = next(r["id"] for r in client.get("/api/batches").json() if r["result"] == "abnormal")
    d = client.get(f"/api/batches/{bid}").json()
    seg = next(s for s in d["segments"] if s["code"] == "A#2")
    assert seg["name"] and seg["onto_version"]
    t = client.get(f"/api/batches/{bid}/trend").json()
    assert t["n"] > 1000 and {g["name"] for g in t["groups"]} >= {"进料", "COT"}
    lg = client.get(f"/api/batches/{bid}/logs", params={"segment_id": seg["id"], "pre_min": 5, "post_min": 5}).json()
    rel = [r for r in lg["logs"] if r["relevant"]]
    assert rel and all(not r["relevant"] for r in lg["logs"][len(rel):])     # 相关日志置顶
    assert any(r["symbol"] == "FEED_UP" for r in rel)
    assert any(r["loop"] is None and not r["relevant"] for r in lg["logs"])  # 其他单元的无关日志仍在窗口内


def test_annotations_and_preset(client):
    bid = "B-2024-12" if any(r["id"] == "B-2024-12" for r in client.get("/api/batches").json()) else \
        client.get("/api/batches").json()[0]["id"]
    n = client.post(f"/api/batches/{bid}/annotations/preset").json()["labeled"]
    assert n > 50
    lg = client.get(f"/api/batches/{bid}/logs").json()["logs"]
    ack = next(r for r in lg if r["action"] == "ACK")
    assert ack["label"] == "irrelevant"
    x = lg[0]
    assert client.post("/api/annotations", json={"op_log_id": x["id"], "label": "unsure"}).json()["ok"]
    assert client.post("/api/annotations", json={"op_log_id": x["id"], "label": "bogus"}).status_code == 400
    row = next(r for r in client.get(f"/api/batches/{bid}/logs").json()["logs"] if r["id"] == x["id"])
    assert row["label"] == "unsure"
    ov = next(r for r in client.get("/api/batches").json() if r["id"] == bid)
    assert ov["annotated"] >= n


def test_manual_boundary_survives_recognition(client, history_data):
    d, _ = history_data
    bid = client.get("/api/batches").json()[0]["id"]
    seg = next(s for s in client.get(f"/api/batches/{bid}").json()["segments"] if s["code"] == "A#1")
    st, en = seg["start_ts"][:19], seg["end_ts"][:19]
    new_end = en[:-2] + ("00" if en[-2:] != "00" else "01")
    sid = client.put(f"/api/segments/{seg['id']}", json={"start_ts": st, "end_ts": new_end}).json()["id"]
    assert client.put(f"/api/segments/{seg['id']}", json={"start_ts": en, "end_ts": st}).status_code == 400
    recognize.main(["--db", str(d / "demo.db"), "--batch", bid])            # 重新识别不覆盖人工修正
    s2 = next(s for s in client.get(f"/api/batches/{bid}").json()["segments"] if s["code"] == "A#1")
    assert s2["id"] == sid and s2["auto_or_manual"] == "manual" and s2["end_ts"] == new_end
    client.delete(f"/api/segments/{sid}/manual")
    s3 = next(s for s in client.get(f"/api/batches/{bid}").json()["segments"] if s["code"] == "A#1")
    assert s3["auto_or_manual"] == "auto"


def test_compare_rounds_and_skeletons(client):
    rows = client.get("/api/batches").json()
    pick = [next(r["id"] for r in rows if r["strategy"] == s and r["result"] == "normal") for s in ("feed_first", "fuel_first")]
    c = client.get("/api/compare", params={"block": "A", "batches": ",".join(pick)}).json()
    skel = {s["skeleton"].split("→")[0] for s in c["skeletons"]}
    assert {"FEED_UP", "FUEL_UP"} <= skel                                    # 两种策略的骨架都出现
    ff = [r for r in c["rounds"] if r["batch"] == pick[1]]
    assert ff and all(r["fuel_delay_s"] is None or r["fuel_delay_s"] < 0 for r in ff if r["skeleton"][0] == "FUEL_UP")
    assert all(len(v) == len(c["rounds"]) for v in c["series"].values())
    assert all(r["settle_min"] > 0 and r["cot_drop_max"] is not None for r in c["rounds"])


def test_step_display_names_cover_every_sfc_code():
    """步序显示名（config/ui.yaml）覆盖本体里的每个步 / 循环块，总览色条不漏段、不重复。"""
    from backend.offline.data import ui_config
    from backend.ontology.loader import load_definitions
    ui = ui_config()
    codes = [str(o.attrs["code"]) for o in load_definitions().by_type("Step", "LoopBlock")]
    assert set(codes) == set(ui["codes"])
    staged = [c for s in ui["stages"] for c in s["codes"]]
    assert sorted(staged) == sorted(c for c in codes if c != "PREP")
    assert all(s["no"] and s["name"] for s in [*ui["stages"], *ui["codes"].values()])


def test_label_suggestions_are_not_stored_and_never_override_manual(client):
    """系统建议默认显示但不入库；采纳全部建议不覆盖人工标注；取消人工标注后退回建议。"""
    logs = {b["id"]: client.get(f"/api/batches/{b['id']}/logs").json()["logs"] for b in client.get("/api/batches").json()}
    bid, lg = next((k, v) for k, v in logs.items()
                   if any(r["action"] == "ACK" for r in v) and all(r["label"] is None for r in v))
    url = f"/api/batches/{bid}/logs"
    by = lambda **k: next(r for r in lg if all(r[a] == b for a, b in k.items()))      # noqa: E731
    up = by(symbol="FEED_UP")
    assert up["suggest"] == by(symbol="FUEL_UP")["suggest"] == "direct"            # 本体中两者都是主导动作
    assert by(symbol="DAMPER")["suggest"] == "response"
    assert by(action="ACK")["suggest"] == "irrelevant" and by(action="CONFIRM")["suggest"] is None
    client.post("/api/annotations", json={"op_log_id": up["id"], "label": "unsure"})
    client.post(f"/api/batches/{bid}/annotations/preset")
    after = {r["id"]: r for r in client.get(url).json()["logs"]}
    assert after[up["id"]]["label"] == "unsure"
    assert all(r["label"] == r["suggest"] for i, r in after.items() if i != up["id"])
    client.post("/api/annotations", json={"op_log_id": up["id"], "label": None})
    row = next(r for r in client.get(url).json()["logs"] if r["id"] == up["id"])
    assert row["label"] is None and row["suggest"] == "direct"


def test_overview_strategies_and_ontology_links(client):
    """总览：每阶段的策略按轮统计，与批次策略一致；链接目标都在当前本体里。"""
    rows = client.get("/api/batches").json()
    lead = {"feed_first": "FEED_UP", "fuel_first": "FUEL_UP"}
    for r in rows:
        assert sum(sum(s["firsts"].values()) for s in r["strategies"]) == r["rounds"]
        abc = [s["firsts"] for s in r["strategies"] if s["code"] in "ABC"]
        other = lead["fuel_first" if r["strategy"] == "feed_first" else "feed_first"]
        assert sum(f.get(lead[r["strategy"]], 0) for f in abc) >= sum(f.get(other, 0) for f in abc)
    lk = client.get("/api/display/overview-links").json()
    ids = [*lk["steps"].values(), *lk["interlocks"].values(), lk["hv_level"], *(x["id"] for v in lk["refs"].values() for x in v)]
    assert all(client.get(f"/api/ontology/object/{i}").status_code == 200 for i in ids)
    trip = next(r for r in rows if r["result"] == "trip")
    assert trip["trip_cause"] in lk["interlocks"] and trip["prescreen"]["issue_round"]
    trend = client.get(f"/api/batches/{trip['id']}/trend").json()["groups"]           # “最低点”链接能在趋势里找到
    names = {g["name"] for g in trend} | {s.get("constraint") for g in trend for s in g["series"]}
    assert all((m.get("group") or m.get("constraint")) in names for m in lk["minimum"].values())


def test_old_ui_yaml_gets_new_defaults(tmp_path, monkeypatch):
    """升级安装保留旧 ui.yaml：缺的配置项取出厂默认，已有的以现场为准。"""
    from backend.offline import data as D
    f = tmp_path / "ui.yaml"
    f.write_text("log_window: {pre_min: 3, post_min: 4}\n", encoding="utf-8")
    monkeypatch.setattr(D, "UI_CFG", f)
    D.ui_config.cache_clear()
    try:
        assert D.ui_config()["log_window"]["pre_min"] == 3 and "overview_links" in D.ui_config()
    finally:
        D.ui_config.cache_clear()
