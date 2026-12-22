"""Online API (开发说明 §9, §11): navigation sessions, WebSocket push and the
simulated DCS panel.

There is deliberately no endpoint that executes a suggestion: the navigation
side only has 已阅 / 不采纳（原因）/ 外操确认 / 许可核对. Writes to the
simulator go only through /dcs (the separate simulated DCS panel) or the
autopilot, which acts like a person at that panel.
"""
from __future__ import annotations

import asyncio
import threading
import time

from fastapi import APIRouter, HTTPException, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from ..online.session import NavSession, load_scenarios
from ..offline.data import offline_config, ui_config
from ..predictor.fopdt import online_config

router = APIRouter()
ctx: dict = {}                 # main.py 注入：con、db_path
SESSIONS: dict[int, "Runner"] = {}
_mu = threading.Lock()


class Runner:
    """后台线程：每 tick_wall_s 推进 speed × tick_wall_s 秒模拟时间。"""

    def __init__(self, nav: NavSession):
        self.nav = nav
        self.stop_flag = False
        self.th = threading.Thread(target=self._run, daemon=True)
        self.th.start()

    def _run(self) -> None:
        dt = online_config()["session"]["tick_wall_s"]
        acc = 0.0
        while not self.stop_flag and (not self.nav.finished or self.nav.post_active):   # 完成后继续跑投后阶段
            t0 = time.monotonic()
            if not self.nav.paused:
                acc += self.nav.speed * dt
                n = int(acc)
                acc -= n
                if n:
                    self.nav.step(n)
            time.sleep(max(0.0, dt - (time.monotonic() - t0)))


def _hearth(o, oid: str) -> str | None:
    """对象所属炉膛：本身是炉膛，或被炉膛 contains（炉管组）。"""
    ob = o[oid]
    if ob.type == "Hearth":
        return ob.attrs.get("hearth")
    for p in o.inn(oid, "contains"):
        if o[p].type == "Hearth":
            return o[p].attrs.get("hearth")
    return None


def _get(sid: int) -> NavSession:
    r = SESSIONS.get(sid)
    if r is None:
        raise HTTPException(404, f"会话 {sid} 不在运行（已结束的会话只能查看记录）")
    return r.nav


# ------------------------------------------------------------------ models
class NewSession(BaseModel):
    scenario: str = "S1"
    furnace: str | None = None          # 被导航的炉（F-001 / F-002）
    speed: float = 10
    autopilot: bool = False
    seed: int = 7
    profile: str | None = None          # 参数组：标准 / 快速（config/profiles.yaml）


class Control(BaseModel):
    action: str                       # pause / resume / stop / speed
    speed: float | None = None


class Check(BaseModel):
    item: str
    checked: bool = True


class Reject(BaseModel):
    reason: str


class Autopilot(BaseModel):
    on: bool
    delay_s: float | None = None
    scale: float | None = None
    confirm_field: bool | None = None


class Write(BaseModel):
    tag: str
    value: float


class Light(BaseModel):
    hearth: str


# ------------------------------------------------------------------ routes
@router.get("/api/online/config")
def config():
    c = online_config()
    scs = load_scenarios()
    furnaces = []
    try:
        con = ctx["con"]()
        try:
            from ..ontology import versions as V
            o = V.load_version(con)
            furnaces = [{"id": f.id, "name": f.name} for f in o.furnaces()]
        finally:
            con.close()
    except LookupError:
        pass
    from ..profiles import listing
    return {"scenarios": [{"id": k, **v} for k, v in scs.items()], "speeds": c["session"]["speeds"], "furnaces": furnaces,
            "profiles": listing(),
            "reject_reasons": c["ui"]["reject_reasons"], "autopilot": c["autopilot"],
            "symbol_text": offline_config()["extract"]["symbol_text"]}


@router.post("/api/online/sessions")
def create(req: NewSession):
    try:
        nav = NavSession(req.scenario, furnace=req.furnace, db_path=ctx["db_path"](), seed=req.seed,
                         autopilot=req.autopilot, speed=req.speed, profile=req.profile)
    except KeyError as e:
        raise HTTPException(400, str(e))
    except LookupError as e:
        raise HTTPException(409, f"本体尚未发布：{e}")
    with _mu:
        for r in list(SESSIONS.values()):          # Demo：同一时间只跑一个会话
            r.stop_flag = True
        SESSIONS.clear()
        SESSIONS[nav.id] = Runner(nav)
    return {"id": nav.id, "onto_version": nav.version}


@router.get("/api/online/sessions")
def sessions():
    c = ctx["con"]()
    try:
        rows = [dict(r) for r in c.execute("SELECT * FROM nav_session ORDER BY id DESC LIMIT 50")]
    finally:
        c.close()
    for r in rows:
        r["live"] = r["id"] in SESSIONS and (not SESSIONS[r["id"]].nav.finished or SESSIONS[r["id"]].nav.post_active)
    return rows


@router.get("/api/online/sessions/{sid}")
def state(sid: int):
    return _get(sid).snapshot()


@router.get("/api/online/sessions/{sid}/record")
def record(sid: int):
    """已结束会话的记录（来自数据库）：建议与事件。"""
    import json
    c = ctx["con"]()
    try:
        s = c.execute("SELECT * FROM nav_session WHERE id=?", (sid,)).fetchone()
        if s is None:
            raise HTTPException(404, "无此会话")
        sug = [dict(r) for r in c.execute("SELECT * FROM suggestion WHERE session_id=? ORDER BY id", (sid,))]
        ev = [dict(r) for r in c.execute("SELECT * FROM event WHERE session_id=? ORDER BY id", (sid,))]
    finally:
        c.close()
    for r in sug:
        for k in [k for k in r if k.endswith("_json") or k == "generated_by"]:
            r[k] = json.loads(r[k]) if r[k] else None
    for r in ev:
        r["payload"] = json.loads(r.pop("payload_json") or "{}")
    return {"session": dict(s), "suggestions": sug, "events": ev}


@router.post("/api/online/sessions/{sid}/control")
def control(sid: int, req: Control):
    nav = _get(sid)
    if req.action == "pause":
        nav.paused = True
    elif req.action == "resume":
        nav.paused = False
    elif req.action == "speed" and req.speed:
        nav.speed = float(req.speed)
    elif req.action == "stop":
        with nav.lock:
            if not nav.finished:
                nav._finish("stopped")
            nav.stop_post()
    else:
        raise HTTPException(400, f"未知操作 {req.action}")
    return {"ok": True, "paused": nav.paused, "speed": nav.speed}


@router.post("/api/online/sessions/{sid}/permit")
def permit(sid: int, req: Check):
    try:
        _get(sid).check_manual(req.item, req.checked)
    except KeyError:
        raise HTTPException(400, f"无此人工核对项 {req.item}")
    return {"ok": True}


@router.post("/api/online/sessions/{sid}/post_check")
def post_check(sid: int, req: Check):
    """投后核对（概要设计 v0.3 §3.4）：勾选人工核对项。"""
    try:
        _get(sid).check_post(req.item, req.checked)
    except KeyError:
        raise HTTPException(400, f"无此投后核对项 {req.item}")
    except ValueError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@router.post("/api/online/sessions/{sid}/enter_main")
def enter_main(sid: int):
    try:
        _get(sid).enter_main()
    except ValueError as e:
        raise HTTPException(409, str(e))
    return {"ok": True}


@router.post("/api/online/sessions/{sid}/confirm_field")
def confirm_field(sid: int):
    _get(sid).confirm_field()
    return {"ok": True}


@router.post("/api/online/sessions/{sid}/suggestions/{gid}/ack")
def ack(sid: int, gid: int):
    try:
        _get(sid).ack(gid)
    except KeyError:
        raise HTTPException(404, "无此建议")
    return {"ok": True}


@router.post("/api/online/sessions/{sid}/suggestions/{gid}/reject")
def reject(sid: int, gid: int, req: Reject):
    if not req.reason.strip():
        raise HTTPException(400, "不采纳须填写原因")
    try:
        _get(sid).reject(gid, req.reason.strip())
    except KeyError:
        raise HTTPException(404, "无此建议")
    return {"ok": True}


@router.get("/api/online/sessions/{sid}/suggestions/{gid}/trace")
def trace(sid: int, gid: int):
    try:
        return _get(sid).trace(gid)
    except KeyError:
        raise HTTPException(404, "无此建议")


@router.post("/api/online/sessions/{sid}/autopilot")
def autopilot(sid: int, req: Autopilot):
    _get(sid).set_autopilot(req.on, delay_s=req.delay_s, scale=req.scale, confirm_field=req.confirm_field)
    return {"ok": True}


# ------------------------------------------------------- simulated DCS panel
@router.get("/api/dcs/{sid}/tags")
def dcs_tags(sid: int):
    """可写位号：来自模拟器的指令表，名称、分组取本体（信号对象、回路 has_signal）。"""
    nav = _get(sid)
    o = nav.onto
    ui = ui_config()
    names, kinds = ui.get("role_names", {}), ui.get("loop_kind_names", {})
    opts, steps = ui.get("role_options", {}), ui.get("role_steps", {})
    out = []
    for tag in sorted(nav.sim.cmd):
        loops = [lid for lid in o.inn(tag, "has_signal") if o[lid].type == "ControlLoop"] if tag in o.objects else []
        kind = o[loops[0]].attrs["kind"] if loops else "switch"
        role = o[tag].attrs.get("role") if tag in o.objects else None
        devs = [d for lid in loops for d in o.out(lid, "controls")]
        devs += o.out(tag, "measures") if tag in o.objects else []                 # 信号 → 所测设备
        hk = next((h for h in (_hearth(o, d) for d in devs) if h), None)
        coil = next((o[d].attrs.get("coil", o[d].name) for d in devs if o[d].type == "Coil"), None)
        label = names.get(role, role or tag)
        label = f"{label}·{coil} 组" if coil else label
        out.append({"tag": tag, "name": label, "role": role, "hearth": hk, "kind_name": kinds.get(kind, kind),
                    "unit": o[tag].attrs.get("unit") if tag in o.objects else None,
                    "kind": kind, "loop": loops[0] if loops else None, "value": nav.sim.cmd[tag],
                    "pv": o[loops[0]].attrs.get("pv") if loops else None, "coil": coil,
                    "options": opts.get(role), "step": steps.get(role, 1)})
    return out


class Inject(BaseModel):
    tag: str
    kind: str | None = None             # bad / frozen / None（恢复）


@router.get("/api/dcs/{sid}/measurements")
def dcs_measurements(sid: int):
    """可注入数据异常的测量位号（演示用）：导航判据 / 约束 / 建议用到的测量值，名称取本体与 ui.yaml。"""
    nav = _get(sid)
    writable = set(nav.sim.cmd)
    out = [{"tag": t, "name": nav._tag_name(t), "redundant": bool(nav.onto[t].attrs.get("redundancy"))}
           for t, *_ in nav.dq.tags if t not in writable and t in nav.onto.objects]
    return sorted(out, key=lambda x: x["tag"])


@router.post("/api/dcs/{sid}/inject")
def dcs_inject(sid: int, req: Inject):
    try:
        _get(sid).inject(req.tag, req.kind)
    except (KeyError, ValueError) as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@router.post("/api/online/sessions/{sid}/degraded_confirm")
def degraded_confirm(sid: int, req: Check):
    """数据异常时人工确认受影响的判定（如“本轮已稳定”）。"""
    try:
        _get(sid).confirm_degraded(req.item)
    except KeyError:
        raise HTTPException(400, f"判定 {req.item} 当前未降级")
    return {"ok": True}


@router.post("/api/dcs/{sid}/write")
def dcs_write(sid: int, req: Write):
    try:
        _get(sid).dcs_write(req.tag, req.value)
    except KeyError as e:
        raise HTTPException(400, str(e))
    return {"ok": True}


@router.post("/api/dcs/{sid}/light")
def dcs_light(sid: int, req: Light):
    return {"ok": _get(sid).dcs_light(req.hearth)}


# ---------------------------------------------------------------- websocket
@router.websocket("/ws/nav/{sid}")
async def ws_nav(ws: WebSocket, sid: int):
    await ws.accept()
    r = SESSIONS.get(sid)
    if r is None:
        await ws.send_json({"error": f"会话 {sid} 不在运行"})
        await ws.close()
        return
    nav = r.nav
    push = online_config()["session"]["push_wall_s"]
    n_ev, t_tr = 0, None
    try:
        while True:
            snap = await asyncio.to_thread(nav.snapshot, n_ev, t_tr)
            snap["full"] = n_ev == 0
            n_ev = snap["n_events"]
            if snap["trend"]:
                t_tr = snap["trend"][-1]["t"]
            await ws.send_json(snap)
            if nav.finished and not nav.post_active:
                await asyncio.sleep(push)
                snap = await asyncio.to_thread(nav.snapshot, n_ev, t_tr)
                await ws.send_json(snap)
                break
            await asyncio.sleep(push)
    except WebSocketDisconnect:
        return
    await ws.close()
