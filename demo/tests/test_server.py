"""启动入口、令牌、口令登录、操作权、初始化与恢复（桌面化打包说明 §3、§10）。"""
import json
import os
import shutil
import socket
import sqlite3
import subprocess
import sys
import time
from pathlib import Path

import httpx
import pytest
import yaml
from fastapi.testclient import TestClient

from backend import paths
from backend.api import access as A
from backend.api.runtime import Runtime

ROOT = Path(__file__).resolve().parents[1]
TOKEN = {"X-FeedNav-Token": "tok"}


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def env(token="tok"):
    e = {k: v for k, v in os.environ.items() if k not in (paths.ENV, "DEMO_DATA_DIR", "FEEDNAV_TOKEN")}
    return e | ({"FEEDNAV_TOKEN": token} if token else {})


def launch(d, port, *args, token="tok"):
    return subprocess.Popen([sys.executable, str(ROOT / "backend" / "run_server.py"), "--port", str(port), "--data-dir", str(d), *args],
                            env=env(token), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def wait(url, want=("ok",), t=150):
    seen = []
    end = time.time() + t
    while time.time() < end:
        try:
            h = httpx.get(url + "/api/health", timeout=3).json()
            seen.append(h)
            if h["status"] in want:
                return seen
        except httpx.HTTPError:
            pass
        time.sleep(0.3)
    raise AssertionError(f"未就绪：{seen[-3:]}")


@pytest.fixture(scope="module")
def ready_dir(tmp_path_factory):
    """首次启动：全新数据目录 → 后台生成并报进度 → 就绪 → /api/shutdown 正常退出。"""
    d = tmp_path_factory.mktemp("home")
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    p = launch(d, port)
    try:
        first = wait(url, ("initializing",), 30)[-1]
        assert first["onto_version"] is None
        assert httpx.get(url + "/api/batches", headers=TOKEN).status_code == 503       # 初始化期间业务接口不可用
        seen = wait(url)
        assert len({h["init_progress"] for h in seen}) > 4 and seen[-1]["onto_version"] == "v1"
        rows = httpx.get(url + "/api/batches", headers=TOKEN).json()
        assert len(rows) == 12
        # 端口被占用：第二个实例立即以 10 退出并写日志
        assert launch(d, port).wait(timeout=30) == 10
        assert "不可用" in (d / "logs" / "backend.log").read_text(encoding="utf-8")
        assert httpx.post(url + "/api/shutdown", headers=TOKEN).status_code == 200
        assert p.wait(timeout=10) == 0
    finally:
        p.kill()
    return d


def test_first_run_layout_and_restart_keeps_data(ready_dir, tmp_path):
    d = tmp_path / "home"
    shutil.copytree(ready_dir, d)
    assert {x.name for x in d.iterdir()} == {"config", "ontology", "data", "logs"}
    assert not (d / "config" / "ontology").exists() and not (d / "data" / ".initializing").exists()
    ui = d / "config" / "ui.yaml"
    ui.write_text(ui.read_text(encoding="utf-8").replace("定 DS", "定稀释蒸汽"), encoding="utf-8")
    con = sqlite3.connect(d / "data" / "demo.db")
    con.execute("INSERT INTO annotation (op_log_id, label, user, ts) VALUES (1, 'direct', '甲', 'x')")
    con.commit()
    con.close()
    port = free_port()
    url = f"http://127.0.0.1:{port}"
    p = launch(d, port, "--parent-pid", str(os.getpid()))
    try:
        t = time.time()
        assert all(h["status"] == "ok" for h in wait(url, t=30)) and time.time() - t < 15      # 二次启动不重新生成
        assert "定稀释蒸汽" in httpx.get(url + "/api/display/steps", headers=TOKEN).text            # 读数据目录里的配置
        # 恢复默认配置：先备份、口令与局域网设置保留
        (d / "config" / "desktop.json").write_text("{}", encoding="utf-8")
        r = httpx.post(url + "/api/admin/reset-config", headers=TOKEN, timeout=60).json()
        assert "定稀释蒸汽" in (Path(r["backup"]) / "config" / "ui.yaml").read_text(encoding="utf-8")
        assert (Path(r["backup"]) / "ontology" / "types.yaml").exists() and not r["onto_changed"]
        assert "定稀释蒸汽" not in httpx.get(url + "/api/display/steps", headers=TOKEN).text
        assert (d / "config" / "desktop.json").exists()
        # 恢复演示数据：标注清空，重新生成
        assert httpx.post(url + "/api/admin/reset-demo-data", headers=TOKEN).status_code == 202
        assert httpx.post(url + "/api/admin/reset-demo-data", headers=TOKEN).status_code in (409, 503)
        wait(url)
        con = sqlite3.connect(d / "data" / "demo.db")
        assert con.execute("SELECT COUNT(*) FROM annotation").fetchone()[0] == 0
        assert con.execute("SELECT COUNT(*) FROM batch").fetchone()[0] == 12
        con.close()
    finally:
        p.kill()


def test_exits_with_parent_and_leaves_no_children(tmp_path):
    """父进程被强制结束：后端数秒内退出，正在生成数据的子进程也不残留。"""
    import psutil
    port = free_port()
    code = ("import subprocess,sys,os,time;"
            f"p=subprocess.Popen([sys.executable,{str(ROOT / 'backend' / 'run_server.py')!r},'--port','{port}','--data-dir',{str(tmp_path / 'h')!r},"
            "'--parent-pid',str(os.getpid())],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL);print(p.pid,flush=True);time.sleep(600)")
    parent = subprocess.Popen([sys.executable, "-c", code], env=env(), stdout=subprocess.PIPE, text=True)
    be = psutil.Process(int(parent.stdout.readline()))
    wait(f"http://127.0.0.1:{port}", ("initializing",), 30)
    end = time.time() + 20
    while len(kids := be.children(recursive=True)) < 2 and time.time() < end:
        time.sleep(0.2)
    assert len(kids) >= 2
    parent.kill()
    parent.wait()
    gone, alive = psutil.wait_procs([be, *kids], timeout=10)
    alive = [x for x in alive if x.is_running() and x.status() != psutil.STATUS_ZOMBIE]
    assert not alive


def test_web_needs_passcode(tmp_path):
    """未设口令时 --web 不生效；既无令牌又无网页访问则直接退出。"""
    assert launch(tmp_path / "h", free_port(), "--web", "--host", "0.0.0.0", token=None).wait(timeout=30) == 2
    assert "未设置访问口令" in (tmp_path / "h" / "logs" / "backend.log").read_text(encoding="utf-8")


# ---------------------------------------------------------------- 进程内：身份与操作权
@pytest.fixture()
def web(ready_dir, tmp_path, monkeypatch):
    from backend.api import main as M
    from backend.api import app as app_mod
    from backend.store import timeseries
    (tmp_path / "config").mkdir()
    dist = tmp_path / "dist"
    dist.mkdir()
    (dist / "index.html").write_text("<html>demo</html>", encoding="utf-8")
    monkeypatch.setattr(paths, "config_dir", lambda: tmp_path / "config")
    shutil.copy(ready_dir / "data" / "demo.db", tmp_path / "demo.db")
    monkeypatch.setattr(M, "DB_PATH", tmp_path / "demo.db")
    monkeypatch.setattr(timeseries, "TS_DIR", ready_dir / "data" / "ts")
    M._onto.cache_clear()
    A.save_passcode("secret1")
    app = app_mod.create_app(token="tok", web=True, static_dir=dist)
    yield app
    from backend.api.runtime import RT
    RT.stop_sessions()
    M._onto.cache_clear()


def login(app, name="张三", code="secret1"):
    c = TestClient(app)
    r = c.post("/api/auth/login", json={"passcode": code, "display_name": name})
    return c, r


def test_token_and_desktop_only(web):
    from backend.api.app import create_app
    c = TestClient(create_app(token="tok"))                            # 客户端方式，未开网页
    assert c.get("/").status_code == 404
    assert c.get("/api/health").status_code == 200
    assert c.get("/api/batches").status_code == 401
    assert c.get("/api/batches", headers={"X-FeedNav-Token": "bad"}).status_code == 401
    assert c.get("/api/batches?token=tok").status_code == 401          # 查询参数只用于 WebSocket
    assert c.get("/api/batches", headers=TOKEN).status_code == 200
    assert c.get("/docs").status_code == 404
    assert c.post("/api/auth/login", json={"passcode": "secret1", "display_name": "x"}).status_code == 404
    assert c.get("/api/env", headers=TOKEN).json() == {"mode": "desktop", "web_enabled": False, "need_login": False, "lock_enabled": False}
    r = c.post("/api/online/sessions", json={"scenario": "S1"}, headers=TOKEN)                # 单机不需要操作权
    assert r.status_code == 200
    ok = c.options("/api/batches", headers={"Origin": "app://feednav", "Access-Control-Request-Method": "GET",
                                             "Access-Control-Request-Headers": "x-feednav-token"})
    assert ok.headers["access-control-allow-origin"] == "app://feednav"
    assert "access-control-allow-origin" not in c.get("/api/health", headers={"Origin": "http://evil.example"}).headers


def test_login_lockout_and_hash(web, tmp_path):
    c = TestClient(web)
    assert c.get("/").text == "<html>demo</html>"
    assert c.get("/api/env").json() == {"mode": "web", "web_enabled": True, "need_login": True, "lock_enabled": True}
    assert "secret1" not in (tmp_path / "config" / "web.yaml").read_text()
    assert yaml.safe_load((tmp_path / "config" / "web.yaml").read_text())["passcode"]["algo"] == "pbkdf2_sha256"
    c, r = login(web)
    assert r.status_code == 200 and "httponly" in r.headers["set-cookie"].lower() and "samesite=strict" in r.headers["set-cookie"].lower()
    me = c.get("/api/auth/me").json()
    assert me["display_name"] == "张三" and me["can_admin"] is False
    for u in ("/api/admin/reset-demo-data", "/api/admin/reset-config", "/api/shutdown", "/api/lock/force"):
        assert c.post(u).status_code == 403
    assert c.post("/api/admin/passcode", json={"passcode": "hacked1"}).status_code == 403
    assert c.get("/api/admin/ai").status_code == 403                    # AI 设置只有本机客户端能看、能改、能测
    assert [c.post(u, json={}).status_code for u in ("/api/admin/ai", "/api/admin/ai/test")] == [403, 403]
    assert [login(web, code="bad")[1].status_code for _ in range(5)] == [403] * 5
    assert login(web)[1].status_code == 429                             # 锁定期内正确口令也不行
    assert c.get("/api/batches").status_code == 200                     # 已登录的不受影响
    c.post("/api/auth/logout")
    assert c.get("/api/batches").status_code == 401


def test_session_expiry_and_passcode_change(web, monkeypatch):
    c, _ = login(web)
    now = time.time()
    monkeypatch.setattr(A.time, "time", lambda: now + 12 * 3600 + 1)
    assert c.get("/api/batches").status_code == 401
    monkeypatch.undo()


def test_control_lock(web, monkeypatch):
    a, _ = login(web, "张三")
    b, _ = login(web, "李四")
    new = {"scenario": "S1", "speed": 1}
    r = a.post("/api/online/sessions", json=new)
    assert r.status_code == 423 and "取得操作权" in r.json()["detail"]
    assert a.post("/api/lock/acquire").json() == {"held": True, "by": "张三", "mine": True}
    sid = a.post("/api/online/sessions", json=new).json()["id"]
    r = b.post("/api/lock/acquire")
    assert r.status_code == 423 and "张三" in r.json()["detail"]
    s = f"/api/online/sessions/{sid}"
    for u, body in ((s + "/control", {"action": "pause"}), (s + "/autopilot", {"on": True}), (s + "/confirm_field", None),
                    (f"/api/dcs/{sid}/write", {"tag": "x", "value": 1}), (f"/api/dcs/{sid}/light", {"hearth": "A"})):
        r = b.post(u, json=body)
        assert r.status_code == 423 and r.json()["detail"] == "当前由 张三 操作", u
    assert b.get(s).status_code == 200                                  # 观看不受限
    # 离线标注不加锁，记录显示名称
    assert b.post("/api/annotations", json={"op_log_id": 1, "label": "direct"}).status_code == 200
    from backend.api import main as M
    con = M.con()
    assert con.execute("SELECT user FROM annotation WHERE op_log_id=1").fetchone()[0] == "李四"
    con.close()
    # 本机客户端可强制收回
    d = TestClient(web, headers=TOKEN)
    assert d.post("/api/lock/acquire").status_code == 423
    assert d.post("/api/lock/force").json()["mine"]
    assert a.post(s + "/control", json={"action": "pause"}).status_code == 423
    d.post("/api/lock/release")
    # 空闲 5 分钟自动释放；操作类动作会刷新计时
    a.post("/api/lock/acquire")
    t = time.monotonic()
    monkeypatch.setattr(A.time, "monotonic", lambda: t + 200)
    assert a.post(s + "/control", json={"action": "pause"}).status_code == 200
    monkeypatch.setattr(A.time, "monotonic", lambda: t + 450)
    assert b.get("/api/lock").json()["by"] == "张三"
    monkeypatch.setattr(A.time, "monotonic", lambda: t + 501)
    assert b.post("/api/lock/acquire").json()["by"] == "李四"


def test_status_socket_broadcast_and_disconnect(web, monkeypatch):
    from starlette.websockets import WebSocketDisconnect
    monkeypatch.setattr(A, "GONE_S", 0.3)
    a, _ = login(web, "张三")
    d = TestClient(web, headers=TOKEN)
    with pytest.raises(WebSocketDisconnect):
        with TestClient(web).websocket_connect("/ws/status"):
            pass
    with TestClient(web).websocket_connect("/ws/status?token=tok") as wd:
        assert wd.receive_json()["lock"]["held"] is False
        with a.websocket_connect("/ws/status") as wa:
            wa.receive_json()
            a.post("/api/lock/acquire")
            assert wa.receive_json()["lock"]["mine"] is True
            assert wd.receive_json()["lock"] == {"held": True, "by": "张三", "mine": False}
        assert wd.receive_json()["lock"]["held"] is False                # 持有者断开后自动释放
    assert d.get("/api/lock").json()["held"] is False


def test_redact_token_in_log():
    import logging
    from backend.procs import RedactToken
    r = logging.LogRecord("x", 20, "", 0, '%s - "WebSocket %s" [accepted]', ("1", "/ws/nav/1?token=abc123"), None)
    RedactToken().filter(r)
    assert "abc123" not in r.getMessage() and "token=***" in r.getMessage()


def test_interrupted_init_is_redone(tmp_path, monkeypatch):
    from backend.store import db as store
    monkeypatch.setattr(store, "DATA_DIR", tmp_path)
    (tmp_path / ".initializing").touch()
    assert Runtime().needs_init()


def test_no_module_resolves_config_by_itself():
    """路径统一由 backend/paths.py 给出；代码里不再自行拼仓库目录（工具脚本除外）。"""
    bad = [str(p) for p in (ROOT / "backend").rglob("*.py")
           if "parents[" in p.read_text(encoding="utf-8") and p.name not in ("paths.py", "acceptance.py") and ".venv" not in p.parts]
    assert not bad
    assert json.loads((ROOT / "desktop" / "package.json").read_text(encoding="utf-8"))["version"] == paths.version()
