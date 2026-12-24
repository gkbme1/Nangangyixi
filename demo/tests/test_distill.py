"""单轮提炼：总结 ↔ 规则往返、校验、草稿与批量提取互不影响、大模型接入与失败回退。"""
import json
import os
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
        if r == 302:
            self.send_header("Location", "/elsewhere")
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
    monkeypatch.setattr(llm.paths, "data_dir", lambda: tmp_path)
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


@pytest.fixture
def ai(tmp_path, monkeypatch):
    """不依赖批次数据：只有设置文件与桩服务。"""
    monkeypatch.setattr(llm.paths, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(llm.paths, "data_dir", lambda: tmp_path)
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    monkeypatch.delenv("FEEDNAV_AI_KEY", raising=False)
    srv = HTTPServer(("127.0.0.1", 0), _LLM)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    _LLM.replies, _LLM.seen = [], []
    c = TestClient(api_main.app)
    c.url, c.dir = f"http://127.0.0.1:{srv.server_port}/v1", tmp_path
    yield c
    srv.shutdown()


def form(c, **kw):
    return {"enabled": True, "base_url": c.url, "model": "m1", "timeout_s": 30, "key": None} | kw


def test_ai_settings_apply_at_once_and_never_return_key(ai):
    assert not llm.public()["enabled"]
    r = ai.post("/api/admin/ai", json=form(ai, base_url=ai.url + "/chat/completions/", key=" sk-1 "))
    assert r.status_code == 200 and r.json()["ai"]["enabled"] and r.json()["base_url"] == ai.url and r.json()["key_state"] == "saved"
    assert "sk-1" not in r.text + ai.get("/api/admin/ai").text
    _LLM.replies = ["正常", "正常"]
    assert llm.chat("s", "u") == "正常" and _LLM.seen[-1][1] == "Bearer sk-1"           # 没有重启
    ai.post("/api/admin/ai", json=form(ai, model="m2"))                                  # 留空沿用密钥
    llm.chat("s", "u")
    assert _LLM.seen[-1][1] == "Bearer sk-1" and _LLM.seen[-1][2]["model"] == "m2"
    if os.name == "posix":
        assert (ai.dir / "ai.local.yaml").stat().st_mode & 0o077 == 0
    assert ai.post("/api/admin/ai", json=form(ai, key="")).json()["key_state"] == "none"
    assert not ai.post("/api/admin/ai", json=form(ai, enabled=False)).json()["ai"]["enabled"]


def test_ai_key_stays_with_its_service(ai, monkeypatch):
    monkeypatch.setenv("FEEDNAV_AI_KEY", "env-k")
    assert ai.post("/api/admin/ai", json=form(ai)).json()["key_state"] == "env"
    ai.post("/api/admin/ai", json=form(ai, base_url="http://10.9.9.9/v1", key="sk-2"))
    _LLM.replies = ["正常"]
    assert ai.post("/api/admin/ai/test", json=form(ai)).json()["ok"]                     # 测试别的地址：不带已保存的密钥，也不改设置
    assert _LLM.seen[-1][1] is None and ai.get("/api/admin/ai").json()["base_url"] == "http://10.9.9.9/v1"
    assert ai.post("/api/admin/ai", json=form(ai)).json()["key_state"] == "none"
    # 手工改了文件里的地址，密钥也不跟过去
    ai.post("/api/admin/ai", json=form(ai, key="sk-3"))
    p = ai.dir / "ai.local.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace(f"base_url: {ai.url}", "base_url: http://10.9.9.9/v1"), encoding="utf-8")
    assert llm.settings()["key"] is None and llm.settings()["key_state"] == "unreadable"


def test_ai_settings_reject_bad_input_and_report_failures(ai):
    for bad in ({"base_url": "10.0.0.8:8000"}, {"base_url": "ftp://a/v1"}, {"base_url": "http://u:p@a/v1"}, {"base_url": "http://a:99999/v1"},
                {"model": " "}, {"timeout_s": 1}, {"key": "密钥"}):
        assert ai.post("/api/admin/ai", json=form(ai, **bad)).status_code == 400, bad
    assert not (ai.dir / "ai.local.yaml").exists()
    _LLM.replies = [401, 404, 302]
    got = [ai.post("/api/admin/ai/test", json=form(ai, key="sk-9")).json() for _ in range(3)]
    assert [g["ok"] for g in got] == [False] * 3 and "密钥" in got[0]["message"] and "模型名" in got[1]["message"] and "跳转" in got[2]["message"]
    assert "连接不上" in ai.post("/api/admin/ai/test", json=form(ai, base_url="http://127.0.0.1:1/v1")).json()["message"]
