"""Navigation session (开发说明 §9.1, §9.2, §9.5).

Per simulated second:
  sim.step() → (autopilot) → new operation logs → runner.on_op → engine.tick →
  runner.tick → constraint monitor → suggestion lifecycle → events.

The ontology version is locked when the session starts. The navigator never
writes to the simulator: operations come from the DCS panel (or the autopilot,
which also acts through the simulator).
"""
from __future__ import annotations

import json
import sqlite3
import threading
from collections import deque
from datetime import datetime
from typing import Any

import numpy as np

from ..engine import advice
from ..engine import dynamic as DY
from ..engine.expr import Engine, ExprError
from ..engine.sfc import SFCRunner
from ..ontology import versions as V
from ..ontology.model import Ontology
from ..predictor.fopdt import Action, online_config
from ..sim.config import load_sim_config
from ..sim.model import FurnaceSim
from ..store import db as store
from .monitor import Monitor
from .pilot import Pilot
from .quality import DataQuality
from .cases import CaseLibrary
from ..profiles import Profile
from .suggest import Builder, sig_value, trace

SCENARIOS_FILE = "scenarios.yaml"


def finite(x):
    """NaN / inf → None（坏值注入后读数为 NaN，JSON 不能编码）。"""
    if isinstance(x, float):
        return x if np.isfinite(x) else None
    if isinstance(x, np.floating):
        return float(x) if np.isfinite(x) else None
    if isinstance(x, dict):
        return {k: finite(v) for k, v in x.items()}
    if isinstance(x, (list, tuple)):
        return [finite(v) for v in x]
    return x


def load_scenarios() -> dict:
    import yaml
    from ..sim.config import CONFIG_DIR
    with open(CONFIG_DIR / SCENARIOS_FILE, encoding="utf-8") as f:
        y = yaml.safe_load(f)
    base = y.get("history", {}).get("conditions", {})
    return {k: {**v, "conditions": {**base, **v.get("conditions", {})}} for k, v in y["online"].items()}


class NavSession:
    def __init__(self, scenario: str = "S1", *, furnace: str | None = None, db_path=None, seed: int = 7,
                 autopilot: bool = False, speed: float = 10.0, onto: Ontology | None = None, persist: bool = True,
                 profile: str | None = None):
        # 参数组（标准 / 快速，config/profiles.yaml）：快速参数组把过程动态与时间类参数按同一比例压缩
        self.profile = Profile.get(profile)
        self.cfg = self.profile.scale("online", online_config())
        scs = load_scenarios()
        if scenario not in scs:
            raise KeyError(f"无场景 {scenario}")
        self.scenario, self.sc = scenario, scs[scenario]
        self.db_path, self.persist = db_path, persist
        con = store.connect(db_path)
        try:
            self.onto = onto or V.load_version(con)            # 会话锁定当前发布版本（§6.7）
        finally:
            con.close()
        self.version = self.onto.version
        # 选炉（概要设计 v0.3 §3.3.1）：被导航炉由模板实例化；同一公用系统供给的另一台炉作为受影响对象
        fids = [f.id for f in self.onto.furnaces()]
        self.fid = furnace or self.onto.meta.get("main_furnace") or fids[0]
        if self.fid not in fids:
            raise KeyError(f"本体版本 {self.version} 中无炉 {self.fid}（可选 {fids}）")
        others = []
        for s in self.onto.by_type("SharedSystem"):
            others += [f for f in self.onto.others(s.id, self.fid) if f not in others]
        self.other = others[0] if others else None
        ov = {"pfx": self.onto[self.fid].attrs["pfx"]}
        if self.other and self.other in self.onto.objects and self.onto[self.other].attrs.get("pfx"):
            ov["other_pfx"] = self.onto[self.other].attrs["pfx"]
        self.sim = FurnaceSim(self.profile.scale("sim", load_sim_config(overrides=ov)), hv=self.sc.get("hv", 1.0),
                              header_base=self.sc.get("header_base"), seed=seed,
                              start_ts=datetime.now().replace(microsecond=0), record=False)
        self.eng = Engine(self.onto, self.fid, profile=self.profile)
        self.runner = SFCRunner(self.eng, online=True)
        self.mon = Monitor(self.onto, self.eng, self.cfg["monitor"])
        self.builder = Builder(self.onto, self.eng, self.mon, self.cfg["suggestion"], full_cfg=self.cfg,
                               sim_cfg=self.sim.cfg, profile=self.profile)
        from ..offline.data import offline_config
        self.tracker, self.hints, self._hinted = DY.Tracker(self.profile.time_scale, offline_config()["dynamic"]["low_step"]), [], set()       # 动态判断型经验
        self.op_hints: list[dict] = []             # 阶段级、事件级操作经验的提示
        self._op_last: dict[str, float] = {}       # 动作 → 最近一次的时刻
        self._op_count: dict[str, int] = {}        # 本阶段内做过几次
        self._op_since: dict[str, float] = {}      # 提示条件从何时起连续成立
        self._op_true: dict[str, float] = {}       # 提示条件最近一次成立的时刻
        self.dyn_every = offline_config()["dynamic"]["eval_every_s"]
        self.builder.conditions = dict(self.sc.get("conditions", {}))     # 工况标签（原料、投料类型、另一台炉）
        self.pred_checks: list[dict] = []          # 每轮用实际动作回算的预测误差（置信度依据）
        # 数据质量（概要设计 v0.3 表 3-6）：判据、约束、建议用到的位号
        self._sug_tags = self.builder.input_tags()
        q_tags = set(self.eng.needed_tags) | self._sug_tags | {k for g in self.mon.groups for k in g.keys}
        self.dq = DataQuality(self.onto, sorted(q_tags), self.cfg["quality"])
        self.data_bad: dict[str, str] = {}
        self.sug_paused: list[str] = []            # 引起建议暂停的位号
        self.first_out: dict | None = None
        self._prev_state = None
        self._round_rec: dict | None = None
        self.post: dict | None = None              # 投后核对（概要设计 v0.3 §3.4）
        self.post_active = False
        self.post_checks: dict[str, bool] = {}
        self.speed = speed
        self.paused = False
        self.lock = threading.RLock()
        self.n_logs = 0
        self.n_alarms = 0
        self.n_trips = 0
        self.events: list[dict] = []
        self.suggestions: list[dict] = []
        self.current_suggestion: dict | None = None
        self.constraints: list[dict] = []
        self.manual_checks: dict[str, bool] = {}
        self.ops: list[dict] = []
        self.trend: deque = deque(maxlen=self.cfg["session"].get("trend_max", 3600))
        self.min_margin: dict[str, dict] = {}
        self.disturbed = False
        self.finished = False
        self.result: str | None = None
        self.summary: dict | None = None
        self._stay_next: float | None = None
        self._steady_was = False
        self._round_end_t: float | None = None
        self.id = self._db_create() if persist else 0
        self.runner.start(0.0)
        self.pilot: Pilot | None = None
        self.pilot_cfg = dict(self.cfg["autopilot"])
        if autopilot:
            self.set_autopilot(True)
        self._event("session_start", scenario=scenario, scenario_name=self.sc["name"], onto_version=self.version,
                    furnace=self.fid, other=self.other)
        self.eng.tick(0.0, self.sim.values)
        self.eng.cur.update(self.sim.values)
        self.conditions = self.identify()
        self.builder.conditions.update(self.condition_tags())
        self._event("conditions", items=self.conditions, text="工况识别")

    # ================================================================ db
    def _con(self) -> sqlite3.Connection:
        return store.connect(self.db_path)

    def _db_create(self) -> int:
        con = self._con()
        try:
            cur = con.execute("INSERT INTO nav_session (start_ts, onto_version, scenario, furnace, profile) VALUES (?,?,?,?,?)",
                              (datetime.now().isoformat(timespec="seconds"), self.version, self.scenario, self.fid,
                               self.profile.name))
            con.commit()
            return cur.lastrowid
        finally:
            con.close()

    def _event(self, kind: str, **payload) -> dict:
        ev = {"t": self.sim.t, "ts": self.sim.ts.isoformat(sep=" "), "kind": kind, **payload}
        self.events.append(ev)
        if self.persist:
            con = self._con()
            try:
                con.execute("INSERT INTO event (session_id, ts, kind, payload_json) VALUES (?,?,?,?)",
                            (self.id, ev["ts"], kind, json.dumps(payload, ensure_ascii=False, default=str)))
                con.commit()
            finally:
                con.close()
        return ev

    def _save_suggestion(self, s: dict) -> None:
        if not self.persist:
            s.setdefault("id", len(self.suggestions))
            return
        con = self._con()
        try:
            cols = (json.dumps(s["actions"], ensure_ascii=False), json.dumps(s.get("generated_by"), ensure_ascii=False),
                    json.dumps(s.get("checked_by"), ensure_ascii=False), json.dumps(s.get("risk_hits"), ensure_ascii=False),
                    json.dumps(s.get("prediction"), ensure_ascii=False), json.dumps(s.get("violations"), ensure_ascii=False),
                    s["status"])
            if "id" not in s:
                cur = con.execute(
                    "INSERT INTO suggestion (session_id, ts, step_code, round_no, actions_json, generated_by, checked_by_json,"
                    " risk_hits_json, prediction_json, violation_json, status) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                    (self.id, s["ts"], s["step"], s.get("round_no"), *cols))
                s["id"] = cur.lastrowid
            else:
                con.execute("UPDATE suggestion SET status=?, actions_json=? WHERE id=?", (s["status"], cols[0], s["id"]))
            con.commit()
        finally:
            con.close()

    # ============================================================ commands
    @property
    def stage(self) -> str | None:
        return self.runner.code

    def set_autopilot(self, on: bool, **cfg) -> None:
        with self.lock:
            self.pilot_cfg.update({k: v for k, v in cfg.items() if v is not None})
            if on and self.pilot is None:
                self.pilot = Pilot(self.sim, self, self.pilot_cfg, profile=self.profile)
                self.pilot.phase = self._pilot_phase()
                self.pilot.sub = "enter"
                if self.pilot.phase not in ("STANDBY",):
                    self.pilot.standby_s = 0
            elif not on:
                self.pilot = None
            self._event("autopilot", on=on, **{k: self.pilot_cfg[k] for k in ("delay_s", "scale")})

    # ------------------------------------------------ 工况识别（v0.3 §3.3.1）
    def identify(self) -> list[dict]:
        """启动时识别并显示工况：原料模式、燃料气热值与压力、原料总管压力、另一台炉状态。"""
        c = self.cfg["conditions"]
        vals = self.sim.values
        out = []
        for key, name in c["from_scenario"].items():
            out.append({"name": name, "value": self.builder.conditions.get(key), "key": key,
                        "source": "场景设定（Demo 无对应信号）"})
        for name, expr in c["signals"].items():
            if expr.startswith("h."):
                for hk, h in self.builder.H.items():
                    v = sig_value(self.eng, vals, expr, {"h": h}, "vote")
                    out.append({"name": f"{name}（炉膛 {hk}）", "value": None if np.isnan(v) else round(v, 3), "source": expr})
            else:
                v = sig_value(self.eng, vals, expr)
                out.append({"name": name, "value": None if np.isnan(v) else round(v, 3), "source": expr})
        hv = self.builder.context(vals).get("hv_level")
        if hv is not None:
            out.append({"name": "热值等级", "value": hv, "key": "hv_level", "source": "派生量 hv_level"})
        if self.other:
            m = self._other_mode()
            out.append({"name": f"另一台炉 {self.other}", "value": c["mode_text"].get(m, m), "key": "other_furnace",
                        "tag": self.condition_tags().get("other_furnace"), "source": "本体 supplies 关系 + 运行状态信号"})
        return out

    def _other_mode(self) -> int | None:
        try:
            tag = self.onto.role(self.other, "mode")
        except KeyError:
            return None
        v = self.sim.values.get(tag)
        return None if v is None else int(round(v))

    def condition_tags(self) -> dict:
        """识别结果 → 经验匹配用的工况标签。"""
        out = {}
        if self.other:
            m = self._other_mode()
            if m is not None:
                out["other_furnace"] = self.cfg["conditions"]["other_furnace_tag"].get(m)
        return out

    # ------------------------------------------------ 预测置信度（v0.3 §3.3.4）
    def low_confidence(self) -> list[str]:
        pc = self.cfg["predictor"]
        reasons = []
        hv = sig_value(self.eng, self.sim.values, "FuelGas.hv")
        lo, hi = pc["valid"]["hv"]
        if not np.isnan(hv) and not lo <= hv <= hi:
            reasons.append(f"燃料气热值 {hv:.2f} 超出模型适用范围 {lo}～{hi}")
        load = self.eng.cur.get(f"DER:load_pct@{self.fid}")
        lo, hi = pc["valid"]["load_pct"]
        if load is not None and not np.isnan(load) and not lo <= load <= hi:
            reasons.append(f"负荷 {load:.0f}% 超出模型适用范围")
        recent = self.pred_checks[-pc["check_rounds"]:]
        if recent:
            err = float(np.mean([x["cot_err"] for x in recent]))
            if err > pc["max_cot_err"]:
                reasons.append(f"本次投料最近 {len(recent)} 轮预测误差 {err:.1f} ℃（> {pc['max_cot_err']} ℃）")
        return reasons

    def _track_round(self, prev_round) -> None:
        """轮内记录实际设定值与 COT；轮结束时用实际动作回算预测，得到模型误差。"""
        r = self.runner
        if not r.is_loop and self._round_rec is None:
            self._prev_state = None
            return
        st = self.builder.state(self.sim.values)
        if r.round is not None and self._round_rec is None:
            self._round_rec = {"round": r.round.code, "t0": self.sim.t - 1, "state": self._prev_state or st, "track": []}
        if self._round_rec is not None:
            self._round_rec["track"].append((self.sim.t, st))
            if r.round is None or r.round.code != self._round_rec["round"]:
                self._finish_round_check()
        self._prev_state = st

    def _finish_round_check(self) -> None:
        rec, self._round_rec = self._round_rec, None
        s0, t0, tr = rec["state"], rec["t0"], rec["track"]
        if len(tr) < 30:
            return
        acts, last = [], {hk: (h.feed_sp, h.qic_op, h.ds_total) for hk, h in s0.hearths.items()}
        for t, st in tr:
            for hk, h in st.hearths.items():
                for i, role in enumerate(("feed_sp", "qic_op", "ds_total")):
                    v = (h.feed_sp, h.qic_op, h.ds_total)[i]
                    if not np.isnan(v) and abs(v - last[hk][i]) > 1e-6:
                        acts.append(Action(t - t0, hk, role, v))
                last[hk] = (h.feed_sp, h.qic_op, h.ds_total)
        n = int(tr[-1][0] - t0)
        pr = self.builder.pred.run(s0, acts, horizon=n)
        errs = []
        for hk in s0.hearths:
            e = [abs(pr.hearths[hk]["cot"][int(t - t0)] - st.hearths[hk].cot) for t, st in tr
                 if int(t - t0) <= n and not np.isnan(st.hearths[hk].cot)]
            if e:
                errs.append(float(np.mean(e)))
        if errs:
            self.pred_checks.append({"round": rec["round"], "cot_err": round(max(errs), 2), "t": self.sim.t})

    def _pilot_phase(self) -> str:
        st = self.stage
        if st is None:
            return "DONE"
        if st == "PREP":
            return "STANDBY" if self.sim.mode != 1 else "PREP"
        return st

    def check_manual(self, item: str, checked: bool) -> None:
        ids = {m["id"] for m in self._permit().get("manual", [])}
        if item not in ids:
            raise KeyError(item)
        with self.lock:
            self.manual_checks[item] = checked

    def _permit(self) -> dict:
        for oid in self.runner.seq:
            p = self.onto[oid].attrs.get("permit")
            if p:
                return p
        return {}

    def permit_status(self) -> dict:
        p = self._permit()
        auto = []
        for it in p.get("auto", []):
            try:
                ok = bool(self.eng._val(self.eng.eval(it["expr"])))
            except (ExprError, KeyError):
                ok = False
            auto.append({**it, "ok": ok})
        manual = [{**m, "ok": bool(self.manual_checks.get(m["id"]))} for m in p.get("manual", [])]
        return {"auto": auto, "manual": manual, "all_ok": all(a["ok"] for a in auto) and all(m["ok"] for m in manual),
                "entered": p.get("confirm_id") in self.eng.runtime["confirmed"] if p else True}

    def enter_main(self) -> None:
        with self.lock:
            if not self._permit():
                raise ValueError("当前本体版本没有许可核对定义")
            ps = self.permit_status()
            if not ps["all_ok"]:
                raise ValueError("许可核对未全部满足")
            self.runner.confirm(self._permit()["confirm_id"], self.sim.t)
            self._event("permit_ok", items=[i["id"] for i in ps["auto"] + ps["manual"]])

    def confirm_field(self, auto: bool = False) -> None:
        """外操确认（§9.5）——这是确认，不是执行。"""
        with self.lock:
            for oid in self.runner.seq:
                c = self.onto[oid].attrs.get("confirm")
                if c and c["id"] not in self.eng.runtime["confirmed"]:
                    self.runner.confirm(c["id"], self.sim.t)
                    self._event("field_confirm", id=c["id"], text=c["text"], by="自动演示" if auto else "导航页")
                    return

    def ack(self, sid: int) -> None:
        with self.lock:
            s = self._sug(sid)
            if s["status"] == "shown":
                s["status"] = "acked"
                self._save_suggestion(s)
                self._event("suggestion_ack", suggestion=sid)

    def reject(self, sid: int, reason: str) -> None:
        with self.lock:
            s = self._sug(sid)
            s["status"], s["reject_reason"] = "rejected", reason
            self._save_suggestion(s)
            self._event("suggestion_reject", suggestion=sid, reason=reason)

    def _sug(self, sid: int) -> dict:
        for s in self.suggestions:
            if s["id"] == sid:
                return s
        raise KeyError(sid)

    def trace(self, sid: int) -> dict:
        return trace(self.onto, self._sug(sid))

    # DCS 面板（§9.7）——写模拟器，不经导航
    def dcs_write(self, tag: str, value: float, actor: str = "内操") -> None:
        with self.lock:
            if tag not in self.sim.cmd:
                raise KeyError(f"{tag} 不可写")
            self.sim.write(tag, float(value), actor=actor)

    def dcs_light(self, hearth: str) -> bool:
        with self.lock:
            return self.sim.field_light_burner(hearth)

    # ================================================================ tick
    def step(self, n: int = 1) -> None:
        for _ in range(n):
            if self.finished and not self.post_active:
                return
            with self.lock:
                if self.finished:
                    self._post_tick()
                else:
                    self._tick()

    def _tick(self) -> None:
        sim = self.sim
        self._disturbance()
        sim.step()
        if self.pilot:
            self.pilot.tick()
        t = sim.t
        new = sim.op_log[self.n_logs:]
        self.n_logs, n_ops = len(sim.op_log), len(self.ops)
        steady_before = self.eng.results.get("CRIT:steady")
        prev_stage, prev_round = self.runner.code, self.runner.round     # 先记下：本秒日志可能开启新轮
        for e in new:
            if e.source == "现场":                 # 在线看不到现场日志（§4.4），外操以确认按钮到达
                continue
            ev = self.runner.on_op(t, e.tag, e.old_value, e.new_value)
            rec = {"t": t, "ts": sim.ts.isoformat(sep=" "), "tag": e.tag, "action": e.action, "old": e.old_value,
                   "new": e.new_value, "note": e.note, "symbol": ev.symbol, "loop": ev.loop, "stage": ev.stage,
                   "round": ev.round, "role": ev.role,
                   "suggestion": self.current_suggestion["id"] if self.current_suggestion else None}
            self.ops.append(rec)
            if self.runner.is_loop and ev.symbol and ev.role in ("leading", "pre_steady") and not (steady_before and steady_before.ok):
                self._event("unsteady_op", tag=e.tag, symbol=ev.symbol, stage=ev.stage,
                            text="未稳态操作：稳态成立前检测到操作，稳态重新计时")
        early = any(o["role"] == "pre_steady" for o in self.ops[n_ops:])
        prev_ev = len(self.runner.events)
        self._quality(t)
        self.eng.tick(t, sim.values)
        self.eng.cur.update(sim.values)            # 许可核对、约束后果等表达式也能读到其余位号的当前值
        self.runner.tick()
        for e in self.runner.events[prev_ev:]:
            self._runner_event(e)
        vals = {**sim.values, **{k: float("nan") for k in self.data_bad}} if self.data_bad else sim.values
        self.constraints = self.mon.update(t, vals, self.runner.code)      # 断数的测点按坏值参与表决
        for r in self.constraints:
            k = f"{r['id']}@{r['scope']}"
            if r["margin"] is not None and r["level"] != "inactive" and (k not in self.min_margin or r["margin"] < self.min_margin[k]["margin"]):
                self.min_margin[k] = {"id": r["id"], "name": r["name"], "group": r["group"], "margin": r["margin"], "t": t}
        self._alarms_trips()
        self._track_round(prev_round)
        self._degraded_events()
        cs = self.current_suggestion
        if early and cs and cs["kind"] == "loop" and cs["status"] in ("shown", "acked"):
            # 建议出来后稳态又被打破、这时动了主导量：不算一轮，建议里的“当前 → 目标”也已过时，作废，重新稳定后按当前值再给
            self._close_suggestion("expired")
            self._event("suggestion_void", suggestion=cs["id"], text="未稳态时已操作，原建议作废；重新稳定后按当前值再给")
        self._suggestion_cycle(prev_stage, prev_round)
        self._dynamic(t, self.ops[n_ops:], prev_stage)
        self._op_scope(t, self.ops[n_ops:], prev_stage)
        if int(t) % self.cfg["session"]["trend_every_s"] == 0:
            self._trend_point()
        if self.runner.finished and not self.finished:
            self._finish("aborted" if self.runner.aborted else "completed")
        elif t >= self.cfg["session"]["max_sim_s"]:
            self._finish("timeout")

    def _dynamic(self, t: float, new: list[dict], prev_stage) -> None:
        """动态判断型经验（已发布的）：只提示观察 / 等待 / 暂停，不产生动作，不影响建议。"""
        r = self.runner
        if r.code != prev_stage:
            self.tracker.reset()
        if not r.is_loop or self.runner.finished:
            self.hints = []
            return
        code = r.round.code if r.round else None
        ended = next((s.end for s in reversed(r.segments) if s.kind == "round" and s.code == self.tracker.code), None)
        syms = [o["symbol"] for o in new if o["symbol"] and o["round"] == code]
        cot = {hk: sig_value(self.eng, self.sim.values, "h.cot_avg", {"h": h}) for hk, h in self.builder.H.items()}
        now = self.tracker.tick(t, code, syms, cot, self.eng.hold_progress("CRIT:steady")[0], ended)
        if self.sug_paused:                                       # 数据异常时不判断
            self.hints = []
            return
        if int(t) % self.dyn_every:
            return
        was = {h["id"]: h for h in self.hints}
        self.hints = []
        for j in DY.hits(self.onto, r.code, now, self.eng):
            a = j.attrs
            h = {"id": j.id, "name": j.name.split("：")[-1], "advice": a["advice"], "text": a["text"], "value": DY.value(j, now, self.eng),
                 "bound": a["bound"]["value"], "unit": a["bound"]["unit"], "source": a["bound"]["source"],
                 "batches": len(a.get("evidence", [])), "since": was[j.id]["since"] if j.id in was else t}
            self.hints.append(h)
            if a.get("log", True) and j.id not in was and (j.id, code or self.tracker.last_code) not in self._hinted:
                self._hinted.add((j.id, code or self.tracker.last_code))
                self._event("dynamic_hint", hint=j.id, advice=a["advice"], text=f"动态判断 {h['name']}：{a['advice']}（{h['value']:g} {h['unit']}，{h['source']} {h['bound']:g}）")

    def _op_scope(self, t: float, new: list[dict], prev_stage) -> None:
        """阶段级、事件级操作经验：条件成立或处在对应阶段时提示核对，不产生动作、不影响单轮建议。"""
        from ..offline import ops as OP, scope as OS
        c, k, code = OS.cfg(), self.profile.time_scale, self.runner.code
        if code != prev_stage:
            self._op_count, self._op_since = {}, {}
        for o in new:
            s = o["symbol"]
            if s:
                if t - self._op_last.get(s, -1e9) > c["scope"]["merge_s"] * k or s not in self._op_count:
                    self._op_count[s] = self._op_count.get(s, 0) + 1
                self._op_last[s] = t
        if self.sug_paused or self.runner.finished or code is None:
            self.op_hints = []
            return
        if int(t) % self.dyn_every:
            return
        ctx, was, out = self.builder.context(self.sim.values), {h["id"]: h for h in self.op_hints}, []
        mine = advice.bound(self.onto, code, "OpExperience", "published")
        for e in mine:
            a = e.attrs
            n = self._op_count.get(a["symbol"], 0)
            on = advice._cond(self.eng, a["trigger"], ctx, True) if a.get("trigger") else a["op_scope"] == OS.STAGE
            if a["op_scope"] == OS.STAGE:
                on = on and n < a["count"]["median"]
            out.append((e.id, on, {"name": OS.say(a["symbol"]), "scope": a["op_scope"], "action": OP.action_text(a), "condition": OP.trigger_text(a), "now": self._op_now(a.get("trigger"), ctx),
                                   "done": n, "usual": OP._times(a["count"]), "batches": a["batches"], "of_batches": a["of_batches"], "source": OP.SOURCE if a["trigger_state"] == OP.STABLE else a["trigger_state"],
                                   "text": a["text"]}, a["symbol"]))
        rule = next((r.attrs["damper_rule"] for r in advice.bound(self.onto, code, "Rule") if isinstance(r.attrs.get("damper_rule"), dict)), None)
        if rule and not any(e.attrs["symbol"] == "DAMPER" for e in mine):       # 没有已发布的经验时用规程默认界限
            o2 = sig_value(self.eng, self.sim.values, "furnace.o2")
            low = o2 < rule["o2_low"]
            out.append((f"RULE-{code}", low or o2 > rule["o2_high"], {"name": OS.say("DAMPER"), "scope": OS.EVENT, "action": f"{OS.say('DAMPER')}，每次 {'+' if low else '−'}{rule['step']:g} %",
                        "condition": f"氧含量{'低于' if low else '高于'} {rule['o2_low' if low else 'o2_high']:g} %", "now": f"氧含量 {o2:.2f} %", "done": self._op_count.get("DAMPER", 0), "usual": None,
                        "batches": None, "of_batches": None, "source": "默认规则（假设）", "text": rule.get("text", "")}, "DAMPER"))
        self.op_hints = []
        for i, on, h, sym in out:
            quiet = h["scope"] == OS.EVENT and t - self._op_last.get(sym, -1e9) < c["online"]["quiet_s"] * k
            if on:
                self._op_true[i] = t
            stay = i in was and h["scope"] == OS.EVENT and t - self._op_true[i] < c["online"]["clear_s"] * k        # 在界限附近来回跳时不闪
            if quiet or not (on or stay):
                self._op_since.pop(i, None)
                continue
            since = self._op_since.setdefault(i, t)
            if h["scope"] == OS.EVENT and not stay and t - since < c["online"]["hold_s"] * k:
                continue
            self.op_hints.append({"id": i, **h, "since": was[i]["since"] if i in was else t})
            if i not in was:
                self._event("op_hint", hint=i, text=f"{h['scope']}操作提示：{h['condition'] + '，' if h['condition'] else ''}历史做法 {h['action']}（{h['source']}）")

    def _op_now(self, expr: str | None, ctx: dict) -> str | None:
        """条件里各变量的当前值。"""
        from ..offline import situation as SI
        out = []
        for x in SI.leaves(SI.tree(expr)) if expr else []:
            q = SI.quantity(x)
            v = [f"{i:.4g}" if isinstance(i, (int, float)) else str(i) for i in SI._values(self.eng, q, ctx) if i is not None]
            if v:
                out.append(f"{q['label']} {' / '.join(v)} {q.get('unit') or ''}".strip())
        return "，".join(out) or None

    def _disturbance(self) -> None:
        d = self.sc.get("disturbance")
        if d and not self.disturbed:
            load = self.eng.cur.get(f"DER:load_pct@{self.eng.fid}")
            if load is not None and not np.isnan(load) and load >= d["at_load_pct"]:
                self.sim.set_hv(d["hv"])
                self.disturbed = True
                self._event("disturbance", text=f"燃料气热值阶跃 → {d['hv']}", hv=d["hv"])

    def _runner_event(self, e: dict) -> None:
        k = e["kind"]
        if k == "stage_change":
            ob = self.onto[f"SFC:{e['stage']}"]
            self._event("stage_change", stage=e["stage"], name=ob.attrs.get("name"))
        elif k == "round_end":
            self._event("round_end", round=e["round"])
        elif k == "inferred":
            self._event("inferred", stage=e["stage"], text="系统推断，未人工确认")
        elif k == "abort":
            self.first_out = self._read_first_out()
            fo = self.first_out
            self._event("abort", first_out=fo,
                        text="停车 / 进料切断，导航中止" + (f"；首出：{fo['name']}（{fo['constraint']} → {fo['interlock'] or '—'}）" if fo else
                                                    "；无首出（如手动关切断阀）"))
        elif k == "fallback":
            txt = (f"负荷回退：{e['load']}% 低于块 {e['from']} 下限，回到 {e['to']}，按回退后的位置给建议" if e.get("to")
                   else f"负荷回退：{e['load']}% 低于块 {e['from']} 下限")
            self._event(k, **{x: y for x, y in e.items() if x not in ("t", "kind")}, text=txt)

    def _read_first_out(self) -> dict | None:
        """停车后读首出（FRIST_TRIP_NUM），按本体约束的 first_out 代码对应到约束与联锁。"""
        try:
            tag = self.onto.role(self.fid, "trip_first")
        except KeyError:
            return None
        code = self.sim.values.get(tag)
        if not code:
            return None
        for c in self.onto.by_type("Constraint"):
            if c.attrs.get("first_out") == int(code):
                ilk = self.onto.out(c.id, "implements")
                return {"code": int(code), "constraint": c.id, "name": c.name, "tag": tag,
                        "interlock": ilk[0] if ilk else None, "interlock_name": self.onto[ilk[0]].name if ilk else None}
        return {"code": int(code), "constraint": None, "name": f"首出代码 {int(code)}（本体中无对应约束）", "tag": tag,
                "interlock": None, "interlock_name": None}

    # ------------------------------------------------ 数据坏值 / 断数（v0.3 表 3-6）
    def _quality(self, t: float) -> None:
        prev = self.data_bad
        bad = self.dq.update(t, self.sim.values)
        self.eng.bad = bad
        for tag in sorted(set(bad) - set(prev)):
            self._event("data_bad", tag=tag, quality=bad[tag], text=f"{tag} {bad[tag]}")
        for tag in sorted(set(prev) - set(bad)):
            self._event("data_ok", tag=tag, text=f"{tag} 数据恢复")
        self.data_bad = dict(bad)

    def _degraded_events(self) -> None:
        cur = set(self.eng.degraded)
        was = getattr(self, "_deg_was", set())
        rel = set(self._stage_criteria())
        for cid in sorted((cur - was) & rel):             # 只对当前位置用到的判定提示；全部列表见快照
            self._event("degraded", criterion=cid, tags=self.eng.degraded[cid],
                        text=f"判定降级为“需人工确认”：{self._crit_text(cid)}（{', '.join(self.eng.degraded[cid])}）")
        self._deg_was = (was & cur) | ((cur - was) & rel)

    def _crit_text(self, cid: str) -> str:
        parts = cid.split(":")
        if cid == "CRIT:steady":
            return "稳态判定"
        if len(parts) == 3:
            kind = {"exit": "跳出判定", "done": "完成判定", "done_manual": "完成判定", "done_inferred": "推断判定"}.get(parts[2], parts[2])
            return f"{parts[1]} {kind}"
        return self.onto[cid].name if cid in self.onto.objects else cid

    def _stage_criteria(self) -> list[str]:
        code = self.runner.code
        if not code:
            return []
        ids = ["CRIT:steady"] if self.runner.is_loop else []
        ids += [c for c in (f"CRIT:{code}:exit", f"CRIT:{code}:done", f"CRIT:{code}:done_manual", f"CRIT:{code}:done_inferred")
                if c in self.eng.crit_tags]
        return ids

    def degraded_status(self) -> list[dict]:
        rel = set(self._stage_criteria())
        return [{"id": cid, "text": self._crit_text(cid), "tags": tags, "current": cid in rel,
                 "manual": cid in self.eng.manual_ok} for cid, tags in sorted(self.eng.degraded.items())]

    def confirm_degraded(self, cid: str) -> None:
        """数据异常时由人工确认受影响的判定（如“本轮已稳定”）。"""
        with self.lock:
            if cid not in self.eng.degraded:
                raise KeyError(cid)
            self.eng.manual_ok[cid] = self.sim.t
            self._event("degraded_confirm", criterion=cid, text=f"人工确认：{self._crit_text(cid)}（数据异常期间）")

    def inject(self, tag: str, kind: str | None) -> None:
        """模拟 DCS 面板：注入坏值 / 断数（演示数据异常处理）。"""
        with self.lock:
            self.sim.inject(tag, kind)
            self._event("inject", tag=tag, inject=kind, actor="演示",
                        text=f"演示注入：{tag} {({'bad': '坏值', 'frozen': '断数'}).get(kind, '恢复')}")

    def _pause_tags(self) -> list[str]:
        """当前位置的建议依赖的位号中，坏值 / 断数且无冗余可替代的那些。"""
        if not self.data_bad or not self.runner.is_loop:
            return []
        code = self.runner.code
        rel = self.eng.map_tags(self.onto.related(f"SFC:{code}")["signals"]) | self._sug_tags
        return self.eng._unusable(rel)

    def _alarms_trips(self) -> None:
        sim = self.sim
        for a in sim.alarms[self.n_alarms:]:
            self._event("alarm", tag=a.tag, type=a.type, value=round(a.value, 3), limit=a.limit)
        self.n_alarms = len(sim.alarms)
        for tr in sim.trips[self.n_trips:]:
            self._event("trip", interlock=tr.interlock, name=tr.name, scope=tr.kind, value=round(tr.value, 3))
        self.n_trips = len(sim.trips)

    # ------------------------------------------------------- suggestions
    def _new_suggestion(self) -> dict:
        self.builder.conditions.update(self.condition_tags())
        low = self.low_confidence() if self.runner.is_loop else []
        s = self.builder.build(self.runner.code, self.sim.values, self.constraints, self.runner.round_no, low)
        s.update(t=self.sim.t, ts=self.sim.ts.isoformat(sep=" "), status="shown", round=None)
        if s["kind"] == "loop":
            s["cases"] = self.find_cases(self.runner.code)
            cov = s["coverage"]
            if cov["status"] == "uncovered":
                cov["text"] += ("。只展示参照案例，仅供参考" if s["cases"] else "。无规则与案例覆盖，请人工判断")
            elif cov["status"] == "conflict":
                cov["text"] += "。不给建议，请人工判断" + ("（参照案例仅供参考）" if s["cases"] else "")
        self._save_suggestion(s)
        self.suggestions.append(s)
        self.current_suggestion = s
        self._stay_next = self.sim.t + self.cfg["suggestion"]["stay_warn_min"] * 60
        if s.get("coverage", {}).get("status", "ok") != "ok":
            self._event("no_advice", suggestion=s["id"], status=s["coverage"]["status"], text=s["coverage"]["text"],
                        cases=[c["batch"] + " " + c["round"] for c in s.get("cases", [])])
        self._event("suggestion", suggestion=s["id"], step=s["step"], round_no=s.get("round_no"),
                    generated_by=(s.get("generated_by") or {}).get("id"), violations=len(s.get("violations") or []),
                    risk_hits=[r["id"] for r in s.get("risk_hits") or []])
        if s.get("violations"):
            self._event("predicted_violation", suggestion=s["id"],
                        items=[{k: v[k] for k in ("id", "name", "group", "value", "bound", "t_s")} for v in s["violations"]],
                        alternative=(s.get("alternative") or {}).get("note"),
                        alternative_ok=bool(s.get("alternative")) and not s["alternative"]["violations"])
        return s

    # ------------------------------------------------ 参照案例（v0.3 §3.3.5）
    def find_cases(self, code: str) -> list[dict]:
        c = self.cfg["cases"]
        try:
            lib = CaseLibrary.get(self.db_path, self.onto, c)
        except Exception as e:                               # 案例库读不到（如无历史数据）：不影响导航
            self._event("cases_error", text=f"参照案例不可用：{e}")
            return []
        if not lib.cases:
            return []
        k = self.profile.time_scale                 # 历史案例是标准参数：当前走势窗口按比例缩短后再比
        step = max(1.0, c["step_s"] * k)
        t0 = self.sim.t - c["pre_s"] * k
        pts = [p for p in self.trend if p["t"] >= t0]
        hk = sorted(self.builder.H)
        def ser(name, agg):
            xs = []
            for p in pts:
                v = [p.get(f"{name}.{h}") for h in hk]
                if any(x is None for x in v):
                    continue
                xs.append((p["t"], agg(v)))
            out, nxt = [], None
            for t, x in xs:                                    # 每 step_s 取一点
                if nxt is None or t >= nxt:
                    out.append(x)
                    nxt = t + step
            return out
        vals = self.sim.values
        b = lambda h: {"h": self.builder.H[h]}
        now = {"load": self.eng.cur.get(f"DER:load_pct@{self.fid}"),
               "tags": dict(self.builder.conditions),
               "cond": {"hv": sig_value(self.eng, vals, "FuelGas.hv"),
                        "fg_p": float(np.mean([sig_value(self.eng, vals, "h.fg_p", b(h), "vote") for h in hk])),
                        "feed_p": float(np.mean([sig_value(self.eng, vals, "h.feed_p", b(h), "vote") for h in hk])),
                        "cot": float(np.mean([sig_value(self.eng, vals, "h.cot_avg", b(h)) for h in hk]))},
               "pre": {"cot": ser("cot_avg", np.mean), "feed": ser("feed_pv", np.sum), "qic": ser("qic_op", np.mean)}}
        if now["load"] is not None:
            now["load"] = float(now["load"])
        return lib.search(code, now, self.fid)

    def _close_suggestion(self, status: str) -> None:
        s = self.current_suggestion
        if s and s["status"] in ("shown", "acked", "executing"):
            s["status"] = status
            self._save_suggestion(s)
        self.current_suggestion = None

    def _suggestion_cycle(self, prev_stage, prev_round) -> None:
        r = self.runner
        code = r.code
        if code != prev_stage:
            cs = self.current_suggestion
            if cs and cs["status"] == "executing" and prev_round is not None and cs.get("round") == prev_round.code:
                cs["deviation"] = self._deviation(cs, prev_round.code)       # 块的最后一轮与切步同一秒结束
                cs["status"] = "done"
                self._save_suggestion(cs)
                self._event("executed", suggestion=cs["id"], round=prev_round.code, deviation=cs["deviation"])
                self.current_suggestion = None
            self._close_suggestion("done" if (self.current_suggestion or {}).get("kind") == "step" else "expired")
            if code and not r.is_loop:
                self._new_suggestion()            # 普通步：显示默认规则的操作要点
            return
        if not code or not r.is_loop:
            return
        paused = self._pause_tags()
        if paused != self.sug_paused:
            if paused:
                s0 = self.current_suggestion
                if s0 and s0["status"] in ("shown", "acked"):
                    self._close_suggestion("suspended")
                self._event("suggestion_paused", tags=paused,
                            text=f"数据异常（{', '.join(paused)}），相关建议暂停；受影响的判定需人工确认")
            else:
                self._event("suggestion_resumed", text="数据恢复，建议恢复")
            self.sug_paused = paused
        if paused:
            return
        s = self.current_suggestion
        steady = self.eng.results.get("CRIT:steady")
        # 本轮开始：执行识别（§9.5）
        if r.round is not None and prev_round is None:
            if s and s["status"] in ("shown", "acked"):
                s["status"], s["round"] = "executing", r.round.code
                self._save_suggestion(s)
                self._event("round_start", round=r.round.code, suggestion=s["id"])
            else:
                self._event("round_start", round=r.round.code, suggestion=None, text="无对应建议（未采纳或建议未出现）")
        # 本轮结束：对比偏差
        if r.round is None and prev_round is not None:
            if s and s["status"] == "executing" and s.get("round") == prev_round.code:
                s["deviation"] = self._deviation(s, prev_round.code)
                s["status"] = "done"
                self._save_suggestion(s)
                self._event("executed", suggestion=s["id"], round=prev_round.code, deviation=s["deviation"])
                self.current_suggestion = None
            elif s and s["status"] == "rejected":
                self.current_suggestion = None
            self._round_end_t = self.sim.t
        s = self.current_suggestion
        wait = self._round_end_t is not None and self.sim.t - self._round_end_t < self.cfg["suggestion"].get("next_round_after_s", 0)
        if s is None and r.round is None and steady and steady.ok and not wait:
            ex = f"CRIT:{code}:exit"
            if not (self.eng.results.get(ex) and self.eng.results[ex].ok) and ex not in self.eng.pending:
                self._new_suggestion()                # 步完成判据已成立（保持中）时不再给下一轮建议
        elif (s and s["status"] in ("shown", "acked") and s.get("coverage", {}).get("status", "ok") != "ok"
              and self.sim.t - s["t"] >= self.cfg["cases"]["recheck_s"]):
            self._close_suggestion("expired")                   # 无建议的卡片定期重新判断（工况可能回到范围内）
        elif s and s["status"] in ("shown", "acked") and self._stay_next and self.sim.t >= self._stay_next:
            mins = (self.sim.t - s["t"]) / 60
            self._event("stay", suggestion=s["id"], minutes=round(mins, 1), text=f"建议已停留 {mins:.0f} 分钟，尚未执行")
            self._stay_next = self.sim.t + self.cfg["suggestion"]["stay_repeat_min"] * 60

    def _deviation(self, s: dict, round_code: str) -> dict:
        """建议 vs 实际：各符号、各炉膛的幅度差，顺序差，遗漏与多余动作。"""
        acts = [o for o in self.ops if o["round"] == round_code and o["symbol"]]
        use = s["alternative"] if s.get("alternative") and s.get("violations") else s
        sug: dict[tuple, float] = {}
        for a in use["actions"]:
            sug[(a["symbol"], a["hearth"])] = sug.get((a["symbol"], a["hearth"]), 0.0) + a["delta"]
        act: dict[tuple, float] = {}
        tag_h = {t: a["hearth"] for a in use["actions"] for t in a["tags"]}
        for o in acts:
            hk = tag_h.get(o["tag"])
            if hk is None:
                lp = o["loop"]
                hk = next((self.onto[d].attrs.get("hearth") for d in self.onto.out(lp, "controls")
                           if self.onto[d].type == "Hearth"), "?") if lp else "?"
            try:
                act[(o["symbol"], hk)] = act.get((o["symbol"], hk), 0.0) + float(o["new"]) - float(o["old"])
            except (TypeError, ValueError):
                pass
        rows = []
        for k in sorted(set(sug) | set(act)):
            a, b = sug.get(k), act.get(k)
            rows.append({"symbol": k[0], "hearth": k[1], "suggested": None if a is None else round(a, 2),
                         "actual": None if b is None else round(b, 2),
                         "diff": None if a is None or b is None else round(b - a, 2),
                         "status": "missing" if b is None else "extra" if a is None else "ok"})
        seq_s = [x for i, x in enumerate(a["symbol"] for a in use["actions"]) if True]
        dedup = lambda xs: [x for i, x in enumerate(xs) if i == 0 or xs[i - 1] != x]
        seq_a = dedup([o["symbol"] for o in acts])
        return {"rows": rows, "order_suggested": dedup(seq_s), "order_actual": seq_a,
                "order_ok": [x for x in seq_a if x in seq_s] == [x for x in dedup(seq_s) if x in seq_a],
                "missing": [f"{r['symbol']}/{r['hearth']}" for r in rows if r["status"] == "missing"],
                "extra": [f"{r['symbol']}/{r['hearth']}" for r in rows if r["status"] == "extra"]}

    # ------------------------------------------------------------ outputs
    def _trend_point(self) -> None:
        p = {"t": self.sim.t, "stage": self.stage}
        for expr in self.cfg["session"]["trend_signals"]:
            name = expr.split(".")[-1]
            for hk, h in self.builder.H.items():
                how = "vote" if name.endswith("_vote") else "mean"
                if name in self.eng.derived:
                    v = self.eng.cur.get(f"DER:{name}@{h}")
                else:
                    v = sig_value(self.eng, self.sim.values, expr, {"h": h}, how)
                p[f"{name}.{hk}"] = None if v is None or (isinstance(v, float) and np.isnan(v)) else round(float(v), 3)
        load = self.eng.cur.get(f"DER:load_pct@{self.eng.fid}")
        p["load_pct"] = None if load is None or np.isnan(load) else round(float(load), 2)
        for expr in self.cfg["session"].get("trend_furnace", []):
            v = sig_value(self.eng, self.sim.values, expr)
            p[expr.split(".")[-1]] = None if np.isnan(v) else round(float(v), 3)
        self.trend.append(p)

    def sfc_view(self) -> list[dict]:
        r = self.runner
        out = []
        segs = {s.code: s for s in r.segments if s.kind != "round"}
        for i, oid in enumerate(r.seq):
            ob = self.onto[oid]
            c = ob.attrs["code"]
            s = segs.get(c)
            st = "pending" if s is None else ("active" if s.end is None and not r.finished else
                                              ("aborted" if s.note == "abort" else
                                               "fallback" if s.note.startswith("负荷回退") else "done"))
            out.append({"code": c, "name": ob.attrs.get("name"), "type": ob.type, "status": st,
                        "start": s.start if s else None, "end": s.end if s else None, "note": s.note if s else "",
                        "rounds": [{"code": x.code, "start": x.start, "end": x.end} for x in r.segments
                                   if x.kind == "round" and x.parent == c]})
        return out

    def snapshot(self, since_event: int = 0, trend_since: float | None = None) -> dict:
        return finite(self._snapshot(since_event, trend_since))

    def _snapshot(self, since_event: int = 0, trend_since: float | None = None) -> dict:
        with self.lock:
            steady = self.eng.results.get("CRIT:steady")
            el, need = self.eng.hold_progress("CRIT:steady")
            return {
                "id": self.id, "scenario": self.scenario, "scenario_name": self.sc["name"], "onto_version": self.version,
                "t": self.sim.t, "ts": self.sim.ts.isoformat(sep=" "), "speed": self.speed, "paused": self.paused,
                "stage": self.stage, "round_no": self.runner.round_no,
                "round": self.runner.round.code if self.runner.round else None,
                "steady": {"ok": bool(steady and steady.ok), "elapsed": round(el), "required": need},
                "sfc": self.sfc_view(), "permit": self.permit_status() if self.stage == "PREP" else None,
                "suggestion": self.current_suggestion, "constraints": self.constraints,
                "events": self.events[since_event:], "n_events": len(self.events),
                "trend": [p for p in self.trend if trend_since is None or p["t"] > trend_since],
                "values": self.dcs_values(),
                "autopilot": {"on": self.pilot is not None, **self.pilot_cfg},
                "lit": {hk: self.sim.lit(hk) for hk in self.builder.H},
                "finished": self.finished, "result": self.result, "summary": self.summary,
                "last_done": self._last_done(), "confirm_pending": self._confirm_pending(),
                "recent_ops": self.ops[-self.cfg["session"]["recent_ops"]:], "burners": self.sim.m["burners_per_hearth"],
                "status": self._status(steady, el, need), "hints": self.hints, "op_hints": self.op_hints,
                "furnace": self.fid, "other_furnace": self.other, "conditions": self.conditions,
                "profile": self.profile.info(),
                "post": self.post, "post_active": self.post_active, "pred_checks": self.pred_checks[-5:],
                "data_quality": {"bad": [{"tag": k, "kind": v, "name": self._tag_name(k)} for k, v in sorted(self.data_bad.items())],
                                 "degraded": self.degraded_status(), "paused": self.sug_paused,
                                 "injected": self.sim.injected},
                "first_out": self.first_out,
            }

    def _last_done(self) -> dict | None:
        for s in reversed(self.suggestions):
            if s.get("deviation"):
                return {k: s.get(k) for k in ("id", "step", "round", "round_no", "deviation", "generated_by", "feed_step")}
        return None

    def _confirm_pending(self) -> dict | None:
        if self.stage is None:
            return None
        c = self.onto[f"SFC:{self.stage}"].attrs.get("confirm")
        if c and c["id"] not in self.eng.runtime["confirmed"]:
            return c
        return None

    def _status(self, steady, el, need) -> dict:
        """导航页当前状态一句话（§9.2 循环块逻辑）。"""
        r = self.runner
        if self.sug_paused and not self.finished:
            return {"kind": "data_bad", "text": f"数据异常（{', '.join(self.sug_paused)}）：建议暂停，受影响的判定需人工确认"}
        if self.finished and self.post_active:
            return {"kind": "post", "text": "投料完成，投后核对中"}
        if self.finished:
            return {"kind": "finished", "text": {"completed": "投料完成", "aborted": "导航中止（停车 / 切断进料）",
                                                 "stopped": "已手动结束", "timeout": "超时结束"}.get(self.result, self.result)}
        if self.stage == "PREP":
            return {"kind": "permit", "text": "许可核对：满足全部条件后点“进入主流程”"}
        if not r.is_loop:
            name = self.onto[f"SFC:{self.stage}"].attrs.get("name")
            return {"kind": "step", "text": f"步 {self.stage}：{name}"}
        if r.round is not None:
            return {"kind": "executing", "text": f"第 {r.round_no} 轮执行中，等待稳态"}
        if not (steady and steady.ok):
            return {"kind": "wait_steady", "text": f"等待稳态（已稳定 {el:.0f}/{need:.0f} s），稳态前不出建议"}
        s = self.current_suggestion
        cov = (s or {}).get("coverage", {}).get("status", "ok")
        if s and s["status"] in ("shown", "acked") and cov != "ok":
            return {"kind": "no_advice", "text": f"第 {r.round_no + 1} 轮：" + ("规则冲突，不给建议，请人工判断" if cov == "conflict" else
                    "无规则与经验覆盖，" + ("参照案例仅供参考" if s.get("cases") else "请人工判断"))}
        if s and s["status"] in ("shown", "acked"):
            mins = (self.sim.t - s["t"]) / 60
            return {"kind": "suggest", "text": f"第 {r.round_no + 1} 轮建议已给出，等待执行（{mins:.0f} 分钟）"}
        if s and s["status"] == "rejected":
            return {"kind": "rejected", "text": "本轮建议未采纳，等待操作"}
        return {"kind": "steady", "text": "稳态"}

    def _tag_name(self, tag: str) -> str:
        """位号的说明：角色名（ui.yaml 的 role_names）+ 所测设备。"""
        from ..offline.data import ui_config
        if tag not in self.onto.objects:
            return tag
        role = self.onto[tag].attrs.get("role")
        dev = (self.onto.out(tag, "measures") or [""])[0]
        nm = ui_config().get("role_names", {}).get(role, role)
        return f"{nm}（{self.onto[dev].name if dev in self.onto.objects else dev}）"

    def dcs_values(self) -> dict:
        return {t: (round(v, 3) if isinstance(v, float) else v) for t, v in self.sim.values.items() if not t.startswith("SIM.")}

    # ----------------------------------------------------------- finish
    def _finish(self, result: str) -> None:
        self.finished = True
        self.result = result
        self._close_suggestion("expired")
        self.summary = self._summary()
        self._event("finished", result=result, summary=self.summary)
        if result == "completed" and self._post_def():
            self.post_active, self._post_t0 = True, self.sim.t
            self.post = self.post_status()
            self._event("post_start", text="投料完成，进入投后核对")
        if self.persist:
            con = self._con()
            try:
                con.execute("UPDATE nav_session SET end_ts=?, result=? WHERE id=?",
                            (datetime.now().isoformat(timespec="seconds"), result, self.id))
                con.commit()
            finally:
                con.close()

    # ------------------------------------------------ 投后核对（v0.3 §3.4）
    def _post_def(self) -> dict:
        for oid in self.runner.seq:
            p = self.onto[oid].attrs.get("post_check")
            if p:
                return {k: [self.profile.scale("post_check", m) for m in v] for k, v in p.items()}
        return {}

    def post_status(self) -> dict:
        p = self._post_def()
        el = self.sim.t - getattr(self, "_post_t0", self.sim.t)
        auto = []
        for it in p.get("auto", []):
            try:
                ok = bool(self.eng._val(self.eng.eval(it["expr"])))
            except (ExprError, KeyError):
                ok = False
            auto.append({**it, "ok": ok})
        manual = [{**m, "ok": bool(self.post_checks.get(m["id"])), "ready": el >= m.get("after_s", 0),
                   "wait_s": max(0, round(m.get("after_s", 0) - el))} for m in p.get("manual", [])]
        return {"auto": auto, "manual": manual, "elapsed_s": round(el), "active": self.post_active,
                "all_ok": all(a["ok"] for a in auto) and all(m["ok"] for m in manual)}

    def check_post(self, item: str, checked: bool = True) -> None:
        with self.lock:
            st = self.post_status()
            m = next((x for x in st["manual"] if x["id"] == item), None)
            if m is None:
                raise KeyError(item)
            if checked and not m["ready"]:
                raise ValueError(f"“{m['text']}”还需等待 {m['wait_s'] / 60:.0f} 分钟")
            self.post_checks[item] = checked
            self._event("post_check", item=item, text=m["text"], checked=checked)
            self._post_update()

    def _post_tick(self) -> None:
        self.sim.step()
        if self.pilot:
            self.pilot.post_tick()
        self.n_logs = len(self.sim.op_log)
        self.eng.tick(self.sim.t, self.sim.values)
        self.eng.cur.update(self.sim.values)
        self.constraints = self.mon.update(self.sim.t, self.sim.values, None)
        self._alarms_trips()
        if int(self.sim.t) % self.cfg["session"]["trend_every_s"] == 0:
            self._trend_point()
        self._post_update()
        if self.post_active and self.sim.t - self._post_t0 >= self.cfg["post"]["max_s"]:
            self.post_active = False
            self._event("post_end", text="投后阶段超时结束", all_ok=self.post["all_ok"])

    def _post_update(self) -> None:
        prev = self.post
        self.post = self.post_status()
        if prev:
            for a, b in zip(prev["auto"], self.post["auto"]):
                if a["ok"] != b["ok"]:
                    self._event("post_check", item=b["id"], text=b["text"], checked=b["ok"], auto=True)
        if self.post["all_ok"] and self.post_active:
            self.post_active = False
            self.summary["post"] = self.post
            self._event("post_end", text="投后核对全部完成", all_ok=True)

    def stop(self) -> None:
        """人工结束导航（含投后阶段），记录写库。"""
        with self.lock:
            if not self.finished:
                self._finish("stopped")
            self.stop_post()

    def stop_post(self) -> None:
        with self.lock:
            if self.post_active:
                self.post_active = False
                self._event("post_end", text="已结束投后阶段", all_ok=self.post["all_ok"] if self.post else False)

    def _summary(self) -> dict:
        """复盘摘要：用时、各步用时与轮数、建议采纳率、执行偏差、最紧余量。"""
        r = self.runner
        steps = [{"code": s.code, "min": round(((s.end or self.sim.t) - s.start) / 60, 1),
                  "rounds": sum(1 for x in r.segments if x.kind == "round" and x.parent == s.code)}
                 for s in r.segments if s.kind != "round"]
        loop_s = [s for s in self.suggestions if s["kind"] == "loop"]
        done = [s for s in loop_s if s["status"] == "done"]
        diffs = [abs(x["diff"]) for s in done for x in s["deviation"]["rows"] if x["diff"] is not None and x["symbol"] == "FEED_UP"]
        tight = sorted(self.min_margin.values(), key=lambda m: m["margin"] / (abs(self._limit(m["id"])) or 1))[:3]
        rv = self.cfg.get("review", {})
        pts = [p for p in self.trend if p["t"] >= rv.get("from_t", 0)]
        dt = self.cfg["session"]["trend_every_s"] / 60
        cot = {}
        if rv.get("cot_constraint") in self.onto.objects:
            lo, hi = self.onto[rv["cot_constraint"]].attrs["limit"]
            stages = {self.onto[s].attrs["code"] for s in self.onto.out(rv["cot_constraint"], "bound_to")}
            cpts = [p for p in pts if not stages or p.get("stage") in stages]      # 只看约束适用的步
            for hk in self.builder.H:
                xs = [p.get(f"cot_avg.{hk}") for p in cpts if p.get(f"cot_avg.{hk}") is not None]
                if xs:
                    cot[hk] = {"min": round(min(xs), 1), "max": round(max(xs), 1), "range": [lo, hi], "stages": sorted(stages),
                               "below_min": round(sum(x < lo for x in xs) * dt, 1), "above_min": round(sum(x > hi for x in xs) * dt, 1)}
        nox = None
        if rv.get("nox_constraint") in self.onto.objects:
            lim = self._limit(rv["nox_constraint"])
            xs = [p["nox"] for p in pts if p.get("nox") is not None]
            if xs:
                nox = {"max": round(max(xs), 1), "mean": round(float(np.mean(xs)), 1), "limit": lim,
                       "over_min": round(sum(x > lim for x in xs) * dt, 1)}
        errs = [x["cot_err"] for x in self.pred_checks]
        return {
            "result": self.result, "total_min": round(self.sim.t / 60, 1), "steps": steps,
            "suggestions": len(loop_s), "adopted": len(done),
            "adoption_rate": round(len(done) / len(loop_s), 2) if loop_s else None,
            "rejected": sum(1 for s in loop_s if s["status"] == "rejected"),
            "predicted_violations": sum(1 for s in loop_s if s.get("violations")),
            "feed_step_dev_mean": round(float(np.mean(diffs)), 3) if diffs else None,
            "unsteady_ops": sum(1 for e in self.events if e["kind"] == "unsteady_op"),
            "inferred_steps": [e["stage"] for e in self.events if e["kind"] == "inferred"],
            "tightest_margins": tight, "onto_version": self.version, "furnace": self.fid,
            "profile": self.profile.name,
            "cot": cot, "nox": nox,                                   # 复盘：COT 与 NOx 情况（v0.3 §3.4）
            "prediction_err": {"rounds": len(errs), "mean": round(float(np.mean(errs)), 2) if errs else None,
                               "max": round(max(errs), 2) if errs else None},
            "low_confidence": sum(1 for s in loop_s if (s.get("confidence") or {}).get("level") == "low"),
            "practice": self.builder.practice,
        }

    def _limit(self, cid: str) -> float:
        lim = self.onto[cid].attrs["limit"]
        return lim if isinstance(lim, (int, float)) else lim[0]
