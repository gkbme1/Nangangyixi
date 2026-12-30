"""单轮提炼：规则与总结同源、改文字由大模型解析并列出差异、校验、草稿与批量提取互不影响、大模型接入与失败回退。"""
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
def test_rule_and_text_come_from_the_same_facts(env, strategy, code, monkeypatch):
    monkeypatch.setattr(llm, "chat", lambda *a: pytest.fail("系统生成不该调用大模型"))
    sid = seg(env, by_strategy(env, strategy), code)
    s = post(env, sid, "summary").json()
    r, m = s["rule"], s["facts"]["measured"]
    assert not s["errors"] and r["skeleton"] == s["facts"]["skeleton"] and r["situation"] == s["facts"]["situation"]
    for k, v in m.items():
        assert r["params"][k] == pytest.approx(v, abs=0.51 if k == "fuel_delay_s" else 0.06), k
    for k, v in r["params"].items():
        assert v is None or f"{abs(v):g}" in s["text"], k                              # 规则里的数值原样出现在文字里
    assert ("先加燃料" in s["text"]) == (r["skeleton"][0] == "FUEL_UP")
    assert post(env, sid, "check", rule=r).json()["text"] == s["text"]


def test_form_edit_rewrites_text_and_bad_values_are_refused(env):
    sid = seg(env, by_strategy(env, "feed_first"), "A#2")
    s = post(env, sid, "summary").json()
    rule = s["rule"]
    with_ = lambda **p: {**rule, "params": {**rule["params"], **p}}
    r = post(env, sid, "check", rule=with_(feed_step=1.875)).json()
    assert "1.875 t/h" in r["text"] and any("与本轮实测" in w for w in r["warnings"])       # 不取整，文字与规则一致
    r = post(env, sid, "check", rule={**with_(fuel_delay_s=-90), "skeleton": ["FUEL_UP", "FEED_UP"]}).json()
    assert r["text"].split("：")[1].startswith("先加燃料") and "90 s" in r["text"] and any("动作顺序" in w for w in r["warnings"]) and not r["errors"]
    assert any("燃料跟进比例" in e for e in post(env, sid, "check", rule=with_(fuel_ratio=None)).json()["errors"])
    assert post(env, sid, "save", rule=with_(fuel_ratio=None)).status_code == 400
    assert "超出合理范围" in post(env, sid, "save", rule=with_(feed_step=99)).json()["detail"]
    r = post(env, sid, "rule", text="随便改改", rule=rule)                                  # 没接大模型：不猜文字
    assert r.status_code == 400 and "直接修改下面的规则" in r.json()["detail"]
    it = post(env, sid, "save", text="别的文字", rule=rule).json()
    assert it["attrs"]["text"] == s["text"]                                              # 保存的文字总由规则写出


def test_draft_survives_extract_then_confirms_and_publishes(env):
    bid = by_strategy(env, "feed_first")
    sid = seg(env, bid, "A#2")
    rule = post(env, sid, "summary").json()["rule"]
    it = post(env, sid, "save", rule=rule).json()
    assert it["type"] == "Case" and it["status"] == "case" and it["attrs"]["evidence"] == [{"batch": bid, "rounds": [2]}]
    assert it["support"]["ok"] and it["support"]["batches"] >= it["support"]["need"] == 2
    status = lambda i, s: env.post(f"/api/experiences/{i}/status", json={"status": s})
    r = status(it["id"], "confirmed")                                                 # 单轮不能直接成为经验
    assert r.status_code == 400 and "历史案例" in r.json()["detail"]
    rec = env.get(f"/api/experiences/{it['id']}/case").json()
    assert rec["ops"][0]["at_s"] == 0 and rec["result"]["steady"] == 1 and rec["measured"]["feed_step"] == rule["params"]["feed_step"]
    assert post(env, sid, "save", rule=rule).json()["id"] == it["id"]       # 草稿可重做，不重复
    env.post("/api/experiences/extract")
    items = {i["id"]: i for i in env.get("/api/experiences").json()["items"]}
    assert items[it["id"]]["status"] == "case" and len(items) > 1
    e = env.post(f"/api/experiences/{it['id']}/induce").json()                        # 归纳：参数来自全部相似轮，不是本轮
    assert e["type"] == "Experience" and e["status"] == "draft" and e["attrs"]["cases"] == [it["id"]]
    assert len(e["attrs"]["evidence"]) == it["support"]["batches"] and e["attrs"]["params"]["feed_step"]["n"] > 1
    env.post("/api/experiences/extract")
    assert e["id"] in {i["id"] for i in env.get("/api/experiences").json()["items"]}
    assert status(e["id"], "confirmed").status_code == 200
    rep = env.post("/api/experiences/publish").json()
    assert rep["published"] and e["id"] in rep["to_publish"] and it["id"] not in rep["to_publish"]
    assert env.get(f"/api/ontology/object/{e['id']}").status_code == 200
    assert env.get(f"/api/ontology/object/{it['id']}").status_code == 404             # 案例不进本体


def test_situation_in_distill_edit_trial_and_replay(env):
    """情况条件组：总结往返、试算、存草稿、经验库修改、回放验证用真实信号判定。"""
    sid = seg(env, by_strategy(env, "feed_first"), "A#3")
    rule = post(env, sid, "summary").json()["rule"]
    cot = {"q": "cot", "op": "ge", "value": {"limit": "规程下限", "offset": 5}, "scope": "both", "hold_s": 60}
    rule["situation"]["items"].append(cot)
    r = post(env, sid, "check", rule=rule).json()
    assert "两炉膛 COT 不低于 规程下限+5 ℃ 持续 1 分钟" in r["text"] and not r["errors"]
    rule["situation"]["items"][-1]["value"] = None
    assert post(env, sid, "check", rule=rule).json()["text"] is None
    assert "还没有填完" in post(env, sid, "save", rule=rule).json()["detail"]

    t = lambda sit, **kw: env.post("/api/situation/trial", json={"block": "A", "situation": sit, "segment_id": sid} | kw).json()
    ok, no = t(r["rule"]["situation"]), t({"join": "and", "items": [{**cot, "value": 900}]})
    assert ok["self"]["hit"] and len(ok["self"]["leaves"]) == 3 and 0 < sum(x["hit"] for x in ok["reference"]) <= len(ok["reference"])
    assert not no["self"]["hit"] and not any(x["hit"] for x in no["reference"] + no["problem"])
    risk = t({"join": "and", "items": [{"q": "p_feed_step", "op": "gt", "value": 3.05}]}, risk=True)
    assert all(x["hit"] for x in risk["problem"]) and risk["problem"] and not any(x["hit"] for x in risk["reference"])
    v = env.get("/api/situation/values", params={"block": "A", "segment_id": sid}).json()
    assert len(v["cot"]["values"]) == 2 and v["cot"]["ref"][0] < v["cot"]["ref"][1]

    vals = lambda w: env.get("/api/situation/values", params={"block": "A", "segment_id": sid, "window_s": w})
    v5, v15 = v["cot_swing"], vals(900).json()                               # 时长不同，本轮值与参考范围跟着变
    assert "cot_swing" in v15 and all(k.endswith("_swing") for k in v15) and vals(300).json()["cot_swing"] == v5 and vals(5).status_code == 400
    assert all(b >= a for a, b in zip(v5["values"], v15["cot_swing"]["values"])) and v15["cot_swing"]["ref"][1] >= v5["ref"][1]
    lim = max(v5["values"]) + 0.05
    sw = lambda w: t({"join": "and", "items": [{"q": "cot_swing", "op": "lt", "value": lim, "scope": "both", "window_s": w}]})
    assert sw(300)["self"]["hit"] and sw(900)["self"]["leaves"][0]["values"] == v15["cot_swing"]["values"] and not any(x["short"] for x in sw(900)["reference"])
    assert sw(900)["self"]["hit"] == (max(v15["cot_swing"]["values"]) < lim)

    case = post(env, sid, "save", rule=r["rule"]).json()
    it = env.post(f"/api/experiences/{case['id']}/induce").json()
    assert "h.cot_avg" in it["attrs"]["conditions"]
    edit = lambda **kw: env.put(f"/api/experiences/{it['id']}", json=kw)
    never = {"join": "and", "items": [*r["rule"]["situation"]["items"][:2], {**cot, "value": 900}]}
    d = edit(situation=never).json()["attrs"]
    assert "h.cot_avg >= 900" in d["conditions"] and "不低于 900 ℃" in d["text"] and "规程下限" not in d["text"]       # 总结开头一起改
    swing = lambda w, x: {"join": "and", "items": [{"q": "cot_swing", "op": "lt", "value": x, "scope": "both", "window_s": w}]}
    d = edit(situation=swing(300, 9)).json()["attrs"]                        # 旧版本保存的总结没写时长，改条件时也要认得出
    d = edit(text=d["text"].replace("前 5 分钟内 COT", " COT")).json()["attrs"]
    d = edit(situation=swing(600, 4)).json()["attrs"]
    assert "swing(h.cot_avg, 600) < 4" in d["conditions"] and "前 10 分钟内 COT 波动 小于 4 ℃" in d["text"] and "小于 9" not in d["text"]
    edit(situation=never)
    rows = {i["id"]: i for i in env.get("/api/experiences").json()["items"]}                # 与已确认 / 已发布经验的包含关系
    for x in rows[it["id"]]["related"]:
        assert rows[x["id"]]["status"] in ("confirmed", "published") and x["extra"] and x["id"] != it["id"]
    wide = next(i for i in rows.values() if i["type"] == "Experience" and i["attrs"]["bind_to"] == "A" and i["status"] == "draft" and i["id"] != it["id"]
                and i["situation"] and i["attrs"]["conditions"] != rows[it["id"]]["attrs"]["conditions"])
    env.put(f"/api/experiences/{wide['id']}", json={"situation": {"join": "and", "items": never["items"][:2]}})
    env.post(f"/api/experiences/{wide['id']}/status", json={"status": "confirmed"})
    rel = {r["id"]: r for r in next(i for i in env.get("/api/experiences").json()["items"] if i["id"] == it["id"])["related"]}[wide["id"]]
    assert rel["narrower"] and "不低于 900 ℃" in rel["extra"] and rel["batches"] >= 1
    env.post(f"/api/experiences/{wide['id']}/status", json={"status": "draft"})
    assert edit(conditions="no_such == 1").status_code == 400 and edit(conditions="hv_level ==").status_code == 400
    assert edit(situation={"join": "and", "items": [{"q": "p_feed_step", "op": "gt", "value": 1}]}).status_code == 400
    env.post(f"/api/experiences/{it['id']}/status", json={"status": "confirmed"})
    used = lambda: env.post("/api/experiences/validate").json()["advice"]["blocks"]["A"]["sources_candidate"]
    for e in env.get("/api/experiences").json()["items"]:                    # 只留这一条，看它在回放里用没用上
        if e["type"] == "Experience" and e["id"] != it["id"]:
            env.post(f"/api/experiences/{e['id']}/status", json={"status": "rejected"})
    assert it["id"] not in used()
    edit(situation=r["rule"]["situation"])
    assert used()[it["id"]] > 0


def test_set_reference_unblocks_save(env):
    bid = by_strategy(env, "feed_first")
    sid = seg(env, bid, "A#5")
    facts = lambda: env.get(f"/api/segments/{sid}/distill/facts").json()
    review = lambda u, why="": env.post(f"/api/batches/{bid}/review", json={"usage": u, "reason": why})
    review("excluded", "试验批次")
    try:
        s = post(env, sid, "summary").json()
        assert s["facts"]["need_reference"] and "参考批次" in s["facts"]["blocked"]
        rule = s["rule"]
        assert post(env, sid, "save", rule=rule).status_code == 400
    finally:
        assert review("reference").status_code == 200
    assert not facts()["need_reference"] and not facts()["blocked"]
    assert post(env, sid, "save", rule=rule).status_code == 200
    env.post("/api/annotations", json={"segment_id": sid, "label": "under"})
    assert facts()["blocked"] and not facts()["need_reference"]                 # 与用途无关的限制不给按钮


def test_eligibility_and_risk(env):
    ab = next(b for b in env.get("/api/batches").json() if b["result"] == "abnormal")
    sid = seg(env, ab["id"], ab["prescreen"]["issue_round"])
    s = post(env, sid, "summary").json()
    r = s
    assert s["facts"]["kind"] == "risk" and not s["facts"]["blocked"] and f"{r['rule']['feed_limit']:g} t/h" in s["text"] and r["rule"]["feed_limit"] < s["facts"]["feed_up"]
    it = post(env, sid, "save", rule=r["rule"]).json()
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


def test_llm_reviews_edited_text_and_lists_differences(env, tmp_path, monkeypatch):
    srv = HTTPServer(("127.0.0.1", 0), _LLM)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    (tmp_path / "ai.yaml").write_text(f"enabled: true\nbase_url: http://127.0.0.1:{srv.server_port}/v1\nmodel: m1\n", encoding="utf-8")
    monkeypatch.setattr(llm.paths, "config_dir", lambda: tmp_path)
    monkeypatch.setattr(llm.paths, "data_dir", lambda: tmp_path)
    monkeypatch.setenv("FEEDNAV_AI_KEY", "k-test")
    monkeypatch.setenv("no_proxy", "127.0.0.1")
    sid = seg(env, by_strategy(env, "feed_first"), "A#3")
    try:
        now = post(env, sid, "summary").json()["rule"]
        assert not _LLM.seen                                                             # 系统生成时不联系大模型
        sit = lambda *x: {"join": "and", "items": [*now["situation"]["items"], *x]}
        ai = lambda **k: json.dumps({"situation": now["situation"], "skeleton": now["skeleton"], "params": now["params"], "unmapped": []} | k, ensure_ascii=False)
        ask = lambda t: post(env, sid, "rule", text=t, rule=now)
        swing = {"q": "cot_swing", "op": "lt", "value": 3, "scope": "both", "window_s": 600}
        _LLM.replies = [ai(), "<think>…</think>```json\n" + ai(situation=sit(swing), params={**now["params"], "feed_step": "2.5", "x": 1}, unmapped=["风很大"]) + "\n```",
                        ai(situation=sit({"q": "made_up", "op": "gt", "value": 1}), skeleton=["FUEL_UP", "FEED_UP", "EVIL"], params={**now["params"], "fuel_delay_s": 84}),
                        ai(situation=sit({**swing, "window_s": None})), 401, "不是 JSON"]
        same = ask(post(env, sid, "check", rule=now).json()["text"]).json()
        assert same["changes"] == [] and same["rule"] == now and not any("没有进入规则" in w for w in same["warnings"])
        r = ask("投料前 10 分钟 COT 波动小于 3 度，风很大，每炉膛提量 2.5 t/h，注意 45 号阀").json()
        assert [(c["label"], c["old"], c["new"]) for c in r["changes"]] == [
            ("条件", None, "两炉膛前 10 分钟内 COT 波动 小于 3 ℃"), ("每轮提量", f"{now['params']['feed_step']:g} t/h/炉膛", "2.5 t/h/炉膛")]
        assert r["missing"] == ["风很大"] and any("数值 45 没有进入规则" in w for w in r["warnings"])       # 不只靠大模型自报
        assert "COT 波动 小于 3 ℃" in r["text"] and "x" not in r["rule"]["params"]
        path, auth, body = _LLM.seen[-1]
        assert path == "/v1/chat/completions" and auth == "Bearer k-test" and body["model"] == "m1" and "cot：COT" in body["messages"][0]["content"]
        assert set(json.loads(body["messages"][1]["content"])) == {"kind", "text"}         # 只发文字，不发操作记录
        r = ask("先加燃料").json()
        assert r["rule"]["skeleton"] == ["FUEL_UP", "FEED_UP"] and r["rule"]["params"]["fuel_delay_s"] == -84 and "动作顺序" in [c["label"] for c in r["changes"]]
        assert any("不认识的判定量" in w for w in r["warnings"])
        assert "前 5 分钟内 COT 波动" in ask("COT 波动小于 3 度").json()["text"]                   # 没说时长：默认 5 分钟
        for _ in range(2):                                                               # 调用失败：不改规则，不猜
            r = ask("x")
            assert r.status_code == 400 and "规则没有改动" in r.json()["detail"] and "k-test" not in r.text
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


def test_loopback_service_bypasses_system_proxy(ai, monkeypatch):
    for u, want in {"http://localhost:1/v1": True, "http://LOCALHOST/v1": True, "http://127.0.0.1:1/v1": True, "http://127.9.9.9/v1": True, "http://[::1]:1/v1": True,
                    "http://10.0.0.8/v1": False, "https://localhost.example.com/v1": False, "http://127.0.0.1.example.com/v1": False, "": False}.items():
        assert llm._is_loopback(u) is want, u
    for k in ("no_proxy", "NO_PROXY"):
        monkeypatch.delenv(k, raising=False)
    conf = lambda url: {"base_url": url, "model": "m", "key": None, "timeout_s": 5}
    monkeypatch.setenv("http_proxy", "http://127.0.0.1:9")                                # 连不上的代理
    _LLM.replies = ["正常", 302]
    assert llm.chat("s", "u", conf(ai.url)) == "正常"
    with pytest.raises(llm.LLMError, match="跳转"):                                       # 直连时仍不跟随跳转
        llm.chat("s", "u", conf(ai.url))
    monkeypatch.setenv("http_proxy", ai.url[:-3])                                          # 非本机地址照旧走代理
    _LLM.replies = ["正常", 302]
    assert llm.chat("s", "u", conf("http://ai.example.com/v1")) == "正常" and _LLM.seen[-1][0] == "http://ai.example.com/v1/chat/completions"
    with pytest.raises(llm.LLMError, match="跳转"):
        llm.chat("s", "u", conf("http://ai.example.com/v1"))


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
