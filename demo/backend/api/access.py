"""身份校验与操作权（桌面化打包说明 §3.4、§10.2）。

两类身份并存：客户端窗口用内部令牌（可管理），浏览器用访问口令登录后的会话 Cookie。
open_access=True 仅用于开发命令 `uvicorn backend.api.main:app` 与测试：不校验、不加锁。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import secrets
import threading
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from urllib.parse import parse_qs

import yaml
from fastapi import APIRouter, HTTPException, Request, Response, WebSocket
from pydantic import BaseModel, Field

from .. import paths

COOKIE = "feednav_session"
SESSION_S = 12 * 3600
IDLE_S = 5 * 60                 # 持有者无操作类动作 → 自动释放
GONE_S = 5                      # 持有者全部连接断开后的宽限（刷新页面不丢操作权）
MAX_FAIL, LOCK_S = 5, 60
MIN_PASSCODE = 6
_ITER = 600_000

PUBLIC = {"/api/health", "/api/env", "/api/auth/login"}
BEFORE_READY = PUBLIC | {"/api/auth/logout", "/api/auth/me", "/api/shutdown", "/ws/status"}


# ------------------------------------------------------------------ 访问口令
def _file():
    return paths.config_dir() / "web.yaml"


def _hash(code: str, salt: bytes, n: int) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", code.encode("utf-8"), salt, n)


def save_passcode(code: str) -> None:
    if len(code) < MIN_PASSCODE:
        raise ValueError(f"访问口令至少 {MIN_PASSCODE} 位")
    salt = secrets.token_bytes(16)
    d = {"passcode": {"algo": "pbkdf2_sha256", "iterations": _ITER, "salt": salt.hex(), "hash": _hash(code, salt, _ITER).hex()}}
    tmp = _file().with_suffix(".tmp")
    tmp.write_text(yaml.safe_dump(d), encoding="utf-8")
    os.replace(tmp, _file())


def _stored() -> dict | None:
    try:
        d = yaml.safe_load(_file().read_text(encoding="utf-8")) or {}
        p = d["passcode"]
        return {"n": int(p["iterations"]), "salt": bytes.fromhex(p["salt"]), "hash": bytes.fromhex(p["hash"])}
    except (OSError, KeyError, TypeError, ValueError, AttributeError, yaml.YAMLError):
        return None


def has_passcode() -> bool:
    return _stored() is not None


def check_passcode(code: str) -> bool:
    p = _stored()
    return bool(p) and hmac.compare_digest(_hash(code, p["salt"], p["n"]), p["hash"])


# ---------------------------------------------------------------------- 身份
@dataclass(frozen=True)
class Client:
    id: str
    name: str
    admin: bool
    kind: str                   # desktop / web / open


DESKTOP = Client("desktop", "本机客户端", True, "desktop")
OPEN = Client("open", "", True, "open")
_current: ContextVar[Client | None] = ContextVar("feednav_client", default=None)


def actor(default: str | None = None) -> str | None:
    """标注、批次用途、经验确认的留痕用：当前登录者的显示名称。"""
    c = _current.get()
    return c.name if c and c.name else default


@dataclass
class Lock:
    """操作权：同一时间只有一个连接方持有。"""
    holder: Client | None = None
    last: float = 0.0
    gone_at: float | None = None
    conns: dict[str, int] = field(default_factory=dict)
    mu: threading.RLock = field(default_factory=threading.RLock)

    def _expire(self) -> None:
        now = time.monotonic()
        if self.holder and (now - self.last > IDLE_S or (self.gone_at is not None and now - self.gone_at > GONE_S)):
            self.holder = None

    def state(self, me: Client | None) -> dict:
        with self.mu:
            self._expire()
            h = self.holder
            return {"held": h is not None, "by": h.name if h else None, "mine": bool(h and me and h.id == me.id)}

    def acquire(self, c: Client, force: bool = False) -> bool:
        with self.mu:
            self._expire()
            if self.holder and self.holder.id != c.id and not force:
                return False
            self.holder, self.last, self.gone_at = c, time.monotonic(), None
            return True

    def release(self, c: Client) -> None:
        with self.mu:
            if self.holder and self.holder.id == c.id:
                self.holder = None

    def use(self, c: Client) -> bool:
        """操作类动作：持有者才放行，并刷新空闲计时。"""
        with self.mu:
            self._expire()
            if not self.holder or self.holder.id != c.id:
                return False
            self.last = time.monotonic()
            return True

    def connected(self, c: Client, d: int) -> None:
        with self.mu:
            n = self.conns[c.id] = self.conns.get(c.id, 0) + d
            if n <= 0:
                del self.conns[c.id]
            if self.holder and self.holder.id == c.id:
                self.gone_at = time.monotonic() if n <= 0 else None


class Access:
    def __init__(self, token: str | None = None, web: bool = False, open_access: bool = False):
        self.token, self.web, self.open = token, web, open_access
        self.lock = Lock()
        self.sessions: dict[str, tuple[Client, float]] = {}
        self.fails: dict[str, list[float]] = {}      # 来源地址 → [次数, 锁定到]
        self.mu = threading.Lock()

    @property
    def lock_enabled(self) -> bool:
        """只有客户端自己用时没有别人可抢，不需要操作权。"""
        return self.web

    def by_token(self, t: str | None) -> Client | None:
        return DESKTOP if self.token and t and hmac.compare_digest(t.encode(), self.token.encode()) else None

    def identify(self, scope) -> Client | None:
        if self.open:
            return OPEN
        h = {k: v for k, v in scope["headers"] if k in (b"x-feednav-token", b"cookie")}
        t = h.get(b"x-feednav-token", b"").decode("latin-1")
        if scope["type"] == "websocket" and not t:
            t = parse_qs(scope.get("query_string", b"").decode("latin-1")).get("token", [""])[0]
        c = self.by_token(t)
        if c or not self.web:
            return c
        sid = self.cookie(h.get(b"cookie", b"").decode("latin-1"))
        with self.mu:
            s = self.sessions.get(sid) if sid else None
            if s and s[1] > time.time():
                return s[0]
            if s:
                del self.sessions[sid]
        return None

    @staticmethod
    def cookie(header: str) -> str | None:
        try:
            m = SimpleCookie(header).get(COOKIE)
        except Exception:
            return None
        return m.value if m else None

    def login(self, ip: str, code: str, name: str) -> str:
        now = time.monotonic()
        with self.mu:                                # 先计数再算哈希，并发请求也不能多试
            n, until = self.fails.get(ip, (0, 0.0))
            if now < until:
                raise HTTPException(429, f"口令错误次数过多，请 {int(until - now) + 1} 秒后再试")
            n += 1
            self.fails[ip] = (0, now + LOCK_S) if n >= MAX_FAIL else (n, 0.0)
        if not check_passcode(code):
            raise HTTPException(403, "访问口令不正确" + (f"，已锁定 {LOCK_S} 秒" if n >= MAX_FAIL else ""))
        sid = secrets.token_urlsafe(32)
        with self.mu:
            self.fails.pop(ip, None)
            t = time.time()
            self.sessions = {k: v for k, v in self.sessions.items() if v[1] > t}
            self.sessions[sid] = (Client(secrets.token_hex(6), name, False, "web"), t + SESSION_S)
        return sid


def is_operation(method: str, path: str) -> bool:
    """操作类动作：模拟 DCS 面板与在线导航的全部写操作（含启动、结束、倍速、外操确认、已阅 / 不采纳）。"""
    return method not in ("GET", "HEAD") and path.startswith(("/api/online/", "/api/dcs/"))


class AccessMiddleware:
    """统一把关：令牌 / Cookie → 初始化状态 → 管理权限 → 操作权。新增接口默认就受保护。"""

    def __init__(self, app, access: Access, runtime):
        self.app, self.a, self.rt = app, access, runtime

    async def __call__(self, scope, receive, send):
        if scope["type"] not in ("http", "websocket"):
            return await self.app(scope, receive, send)
        path = scope["path"]
        if not path.startswith(("/api/", "/ws/")):   # 静态页面：没开网页访问时根本没有挂载
            return await self.app(scope, receive, send)
        me = self.a.identify(scope)
        scope.setdefault("state", {})["client"] = me
        err = self._deny(scope, path, me)
        if err:
            if scope["type"] == "websocket":
                await receive()
                return await send({"type": "websocket.close", "code": 4401 if err[0] == 401 else 1013})
            body = json.dumps({"detail": err[1]}, ensure_ascii=False).encode("utf-8")
            await send({"type": "http.response.start", "status": err[0],
                        "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
            return await send({"type": "http.response.body", "body": body})
        tk = _current.set(me)
        try:
            await self.app(scope, receive, send)
        finally:
            _current.reset(tk)

    def _deny(self, scope, path: str, me: Client | None) -> tuple[int, str] | None:
        if path not in PUBLIC and me is None:
            return 401, "未登录或会话已过期"
        if self.rt.status != "ok" and path not in BEFORE_READY:
            return 503, self.rt.message or "正在初始化"
        if (path.startswith("/api/admin/") or path == "/api/shutdown" or path == "/api/lock/force") and not me.admin:
            return 403, "只有本机客户端可以执行此操作"
        if self.a.lock_enabled and scope["type"] == "http" and is_operation(scope["method"], path) and not self.a.lock.use(me):
            by = self.a.lock.state(me)["by"]
            return 423, f"当前由 {by} 操作" if by else "请先取得操作权"
        return None


# ---------------------------------------------------------------------- 接口
class LoginIn(BaseModel):
    passcode: str = Field(max_length=200)
    display_name: str = Field(max_length=40)


class PasscodeIn(BaseModel):
    passcode: str = Field(max_length=200)


def build_router(a: Access, rt) -> APIRouter:
    r = APIRouter()

    def onto_version() -> str | None:
        from ..ontology import versions as V
        from . import main as M
        con = M.con()
        try:
            return V.current_version(con)
        finally:
            con.close()

    @r.get("/api/health")
    def health():
        return {"status": rt.status, "version": paths.version(), "init_progress": rt.progress, "message": rt.message,
                "onto_version": onto_version() if rt.status == "ok" else None}

    @r.get("/api/env")
    def env(req: Request):
        me: Client | None = req.state.client
        return {"mode": "desktop" if me and me.kind == "desktop" else "dev" if a.open else "web",
                "web_enabled": a.web, "need_login": me is None, "lock_enabled": a.lock_enabled}

    @r.post("/api/auth/login")
    def login(b: LoginIn, req: Request, resp: Response):
        if not a.web:
            raise HTTPException(404, "未开启网页访问")
        name = " ".join(b.display_name.split())[:20]
        if not name:
            raise HTTPException(400, "请填写显示名称")
        sid = a.login(req.client.host if req.client else "?", b.passcode, name)
        resp.set_cookie(COOKIE, sid, max_age=SESSION_S, httponly=True, samesite="strict", path="/")
        return {"ok": True}

    @r.post("/api/auth/logout")
    def logout(req: Request, resp: Response):
        sid = req.cookies.get(COOKIE)
        with a.mu:
            s = a.sessions.pop(sid, None) if sid else None
        if s:
            a.lock.release(s[0])
        resp.delete_cookie(COOKIE, path="/")
        return {"ok": True}

    @r.get("/api/auth/me")
    def me(req: Request):
        c: Client = req.state.client
        return {"display_name": c.name, "client_id": c.id, "can_admin": c.admin}

    @r.get("/api/lock")
    def lock(req: Request):
        return a.lock.state(req.state.client)

    @r.post("/api/lock/acquire")
    def acquire(req: Request):
        c = req.state.client
        if not a.lock.acquire(c):
            raise HTTPException(423, f"当前由 {a.lock.state(c)['by']} 操作")
        return a.lock.state(c)

    @r.post("/api/lock/release")
    def release(req: Request):
        a.lock.release(req.state.client)
        return a.lock.state(req.state.client)

    @r.post("/api/lock/force")
    def force(req: Request):
        a.lock.acquire(req.state.client, force=True)
        return a.lock.state(req.state.client)

    @r.post("/api/shutdown")
    def shutdown():
        if rt.on_shutdown is None:
            raise HTTPException(409, "开发方式请直接结束命令")
        rt.stop_sessions()
        rt.on_shutdown()
        return {"ok": True}

    @r.post("/api/admin/reset-demo-data", status_code=202)
    def reset_data():
        if not rt.start_background(force=True):
            raise HTTPException(409, "正在初始化")
        return {"ok": True}

    @r.post("/api/admin/reset-config")
    def reset_config():
        try:
            return rt.reset_config()
        except RuntimeError as e:
            raise HTTPException(409, str(e))

    @r.post("/api/admin/passcode")
    def passcode(b: PasscodeIn):
        try:
            save_passcode(b.passcode)
        except ValueError as e:
            raise HTTPException(400, str(e))
        with a.mu:                                   # 换口令后已登录的浏览器须重新登录
            a.sessions.clear()
        return {"ok": True}

    @r.get("/api/admin/passcode")
    def passcode_set():
        return {"set": has_passcode()}

    @r.websocket("/ws/status")
    async def ws_status(ws: WebSocket):
        """每个页面都连着：推送初始化状态与操作权变化，断开即视为该页面离开。"""
        import asyncio
        c: Client = ws.state.client
        await ws.accept()
        a.lock.connected(c, 1)
        recv, last = None, None
        try:
            while a.identify(ws.scope):              # 会话过期 / 退出登录后断开
                cur = {"status": rt.status, "progress": rt.progress, "message": rt.message, "lock": a.lock.state(c)}
                if cur != last:
                    await ws.send_json(cur)
                    last = cur
                recv = recv or asyncio.ensure_future(ws.receive())
                done, _ = await asyncio.wait({recv}, timeout=0.5)
                if done:
                    if recv.result()["type"] == "websocket.disconnect":
                        recv = None
                        return
                    recv = None
            await ws.close(4401)
        except Exception:
            return                                   # 发送时对端已断开
        finally:
            if recv:
                recv.cancel()
            a.lock.connected(c, -1)

    return r
