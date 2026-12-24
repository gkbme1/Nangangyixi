"""单轮提炼：总结 ↔ 规则往返、校验、草稿与批量提取互不影响、大模型接入与失败回退。"""
import json
import shutil
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from backend import paths
from backend.api import main as api_main
from backend.offline import llm, recognize
from backend.store import timeseries


@pytest.fixture(scope="module")
def env(history_data, tmp_path_factory):
    d = tmp_path_factory.mktemp("distill")
    shutil.copy(history_data[0] / "demo.db", d / "demo.db")               # 用副本：本文件会发布新本体版本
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


def seg(c, bid, code):
    return next(s["id"] for s in c.get(f"/api/batches/{bid}").json()["segments"] if s["code"] == code)


def post(c, sid, what, **body):
    return c.post(f"/api/segments/{sid}/distill/{what}", json=body)


def by_strategy(c, s):
    return next(b["id"] for b in c.get("/api/batches").json() if b["strategy"] == s and (b["review"] or {}).get("usage") == "reference")


@pytest.mark.parametrize("strategy,code", [("feed_first", "A#2"), ("fuel_first", "A#2"), ("feed_first", "B#1"), ("feed_first", "D#1")])
def test_summary_round_trips_to_rule(env, strategy, code):
    sid = seg(env, by_strategy(env, strategy), code)
    s = post(env, sid, "summary").json()
    r = post(env, sid, "rule", text=s["text"]).json()
    assert s["by"] == r["by"] == "template" and not s["ai"]["enabled"] and not r["errors"]
    for k, v in s["facts"]["measured"].items():
        assert r["rule"]["params"][k] == pytest.approx(v, abs=0.06), k
    assert r["rule"]["skeleton"] == s["facts"]["skeleton"]


def test_edited_summary_changes_rule_and_bad_values_are_refused(env):
    sid = seg(env, by_strategy(env, "feed_first"), "A#2")
    t = "热值正常、负荷 10～60% 时：先加燃料，按 2.5 %/(t/h) 折算，约 90 秒后每炉膛提量 1.5 t/h，不调风门；稳定后等待 4 分钟再进行下一轮。"
    r = post(env, sid, "rule", text=t).json()
    assert r["rule"]["skeleton"] == ["FUEL_UP", "FEED_UP"] and r["rule"]["load"] == [10, 60]
    assert r["rule"]["params"] == {"feed_step": 1.5, "fuel_ratio": 2.5, "fuel_delay_s": -90, "wait_min": 4}
    assert any("动作顺序" in w for w in r["warnings"])
    miss = post(env, sid, "rule", text="热值正常时每炉膛提量 2 t/h。").json()
    assert any("燃料跟进比例" in e for e in miss["errors"])                       # 没写的不拿实测值代填
    assert post(env, sid, "save", text="x", rule=miss["rule"]).status_code == 400
    bad = {**r["rule"], "params": {**r["rule"]["params"], "feed_step": 99}}
    assert "超出合理范围" in post(env, sid, "save", text=t, rule=bad).json()["detail"]
    back = post(env, sid, "check", rule={**r["rule"], "params": {**r["rule"]["params"], "feed_step": 1.8}}).json()
    assert "1.8 t/h" in back["text"] and post(env, sid, "rule", text=back["text"]).json()["rule"]["params"]["feed_step"] == 1.8


def test_draft_survives_extract_then_confirms_and_publishes(env):
    bid = by_strategy(env, "feed_first")
    sid = seg(env, bid, "A#2")
    text = post(env, sid, "summary").json()["text"]
    rule = post(env, sid, "rule", text=text).json()["rule"]
    it = post(env, sid, "save", text=text, rule=rule).json()
    assert it["attrs"]["origin"] == "round" and it["attrs"]["evidence"] == [{"batch": bid, "rounds": [2]}]
    assert post(env, sid, "save", text=text, rule=rule).json()["id"] == it["id"]       # 草稿可重做，不重复
    env.post("/api/experiences/extract")
    items = {i["id"]: i for i in env.get("/api/experiences").json()["items"]}
    assert items[it["id"]]["status"] == "draft" and len(items) > 1
    assert env.post(f"/api/experiences/{it['id']}/status", json={"status": "confirmed"}).status_code == 200
    assert "驳回" in post(env, sid, "save", text=text, rule=rule).json()["detail"]
    rep = env.post("/api/experiences/publish").json()
    assert rep["published"] and it["id"] in rep["to_publish"]
    assert env.get(f"/api/ontology/object/{it['id']}").status_code == 200


def test_eligibility_and_risk(env):
    ab = next(b for b in env.get("/api/batches").json() if b["result"] == "abnormal")
    sid = seg(env, ab["id"], ab["prescreen"]["issue_round"])
    s = post(env, sid, "summary").json()
    r = post(env, sid, "rule", text=s["text"]).json()
    assert s["facts"]["kind"] == "risk" and not s["facts"]["blocked"] and r["rule"]["feed_limit"] < s["facts"]["feed_up"]
    it = post(env, sid, "save", text=s["text"], rule=r["rule"]).json()
    assert it["type"] == "RiskPattern" and it["attrs"]["trigger"].startswith("proposed.feed_step >")
    assert "没有超过正常做法" in post(env, seg(env, ab["id"], "A#1"), "summary").json()["facts"]["blocked"]
    ref = by_strategy(env, "fuel_first")
    sid = seg(env, ref, "A#1")
    env.post("/api/annotations", json={"segment_id": sid, "label": "under"})
    assert "调整不足" in post(env, sid, "summary").json()["facts"]["blocked"]
    assert post(env, seg(env, ref, "A"), "summary").status_code == 400                  # 只能选一轮


class _LLM(BaseHTTPRequestHandler):
    replies: list = []
    seen: list = []

    def do_POST(self):
        self.seen.append((self.path, self.headers.get("Authorization"), json.loads(self.rfile.read(int(self.headers["Content-Length"])))))
        r = self.replies.pop(0)
        self.send_response(r if isinstance(r, int) else 200)
        self.end_headers()
        if not isinstance(r, int):
            self.wfile.write(json.dumps({"choices": [{"message": {"content": r}}]}).encode())

    def log_message(self, *a):
        pass


def test_llm_used_checked_and_falls_back(env, tmp_path, monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _LLM)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    (tmp_path / "ai.yaml").write_text(f"enabled: true\nbase_url: http://127.0.0.1:{srv.server_port}/v1\nmodel: m1\n", encoding="utf-8")
    monkeypatch.setattr(llm.paths, "config_dir", lambda: tmp_path)
    monkeypatch.setenv("FEEDNAV_AI_KEY", "k-test")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    sid = seg(env, by_strategy(env, "feed_first"), "A#3")
    try:
        _LLM.replies = ["<think>…</think>每炉膛提量 77.7 t/h。",
                        '```json\n{"hv_level":"正常","load":[0,70],"skeleton":["FEED_UP","FUEL_UP","EVIL"],"params":{"feed_step":3,"fuel_ratio":"2.7","x":1}}\n```', 401, "不是 JSON"]
        s = post(env, sid, "summary").json()
        assert s["by"] == "ai" and s["text"] == "每炉膛提量 77.7 t/h。" and "77.7" in s["warnings"][0]
        path, auth, body = _LLM.seen[0]
        assert path == "/v1/chat/completions" and auth == "Bearer k-test" and body["model"] == "m1"
        r = post(env, sid, "rule", text=s["text"]).json()
        assert r["by"] == "ai" and r["rule"]["skeleton"] == ["FEED_UP", "FUEL_UP"] and "x" not in r["rule"]["params"]
        s = post(env, sid, "summary").json()
        assert s["by"] == "template" and "401" in s["warnings"][0] and "k-test" not in json.dumps(s)
        assert post(env, sid, "rule", text=s["text"]).json()["by"] == "template"
    finally:
        srv.shutdown()


def test_upgrade_adds_new_config_files_only(tmp_path, monkeypatch):
    monkeypatch.setenv(paths.ENV, str(tmp_path))
    paths.init(tmp_path)
    (tmp_path / "config" / "ai.yaml").unlink()
    (tmp_path / "config" / "ui.yaml").write_text("a: 1\n", encoding="utf-8")
    paths.init(tmp_path)
    assert (tmp_path / "config" / "ai.yaml").exists() and (tmp_path / "config" / "ui.yaml").read_text(encoding="utf-8") == "a: 1\n"
