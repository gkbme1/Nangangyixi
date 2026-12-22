"""Simulated operator (开发说明 §4).

Ticks once per simulated second, drives the plant through the SFC
(热备 → 1–12 → 13 → A → 17 → 18 → B → 19 → C → D → 21), writes operations
through the simulator (so they land in op_log) and records the *true* step /
round boundaries, which later serve as ground truth for batch recognition.
Boundary convention follows §7.2: a "held for N s" condition ends a stage at
the moment the condition *started* holding.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Callable

import numpy as np
import yaml

from ..sim.model import FurnaceSim, MODE_RUN, vote

CONFIG = Path(__file__).resolve().parents[2] / "config" / "operator.yaml"


def load_operator_config(path: str | Path | None = None) -> dict:
    with open(path or CONFIG, encoding="utf-8") as f:
        return yaml.safe_load(f)


@dataclass
class Style:
    strategy: str = "feed_first"      # feed_first / fuel_first
    feed_step: float = 2.0
    fuel_ratio: float = 2.4
    fuel_delay: float = 30.0
    wait_extra: float = 30.0
    damper_policy: int = 1
    cot_step: float = 10.0
    mistake_round: int | None = None  # 循环块 A 中第几轮“调过头”
    mistake_factor: float = 2.5
    drift_correct: float = 0.7        # 跟燃料时顺带修正 COT 累积偏差的力度（0 = 不修正）

    @classmethod
    def random(cls, rng: np.random.Generator, ocfg: dict, **override) -> "Style":
        s = ocfg["styles"]
        u = lambda k: float(rng.uniform(*s[k]))
        st = cls(
            strategy="feed_first",
            feed_step=round(u("feed_step") * 2) / 2,
            fuel_ratio=round(u("fuel_ratio"), 2),
            fuel_delay=round(u("fuel_delay")),
            wait_extra=round(u("wait_extra")),
            damper_policy=int(rng.integers(0, 2)),
            cot_step=round(u("cot_step")),
            mistake_round=int(rng.integers(2, 5)) if rng.random() < s["mistake_prob"] else None,
            mistake_factor=s["mistake_factor"],
            drift_correct=round(u("drift_correct"), 2),
        )
        for k, v in override.items():
            setattr(st, k, v)
        return st


def _slope_per_min(buf: deque, n: int) -> float:
    if len(buf) < n:
        return float("inf")
    y = np.fromiter(buf, float)[-n:]
    x = np.arange(n, dtype=float)
    x -= x.mean()
    return float((x * (y - y.mean())).sum() / (x * x).sum() * 60.0)


class SteadyTracker:
    """操作员看平稳：COT、进料、燃料气压力在 A、B 两个炉膛都平稳并持续 hold_s 秒。
    ts：参数组的时间比例（快速参数组 < 1）：时间窗与保持时间按比例缩短，斜率折回标准时间。"""

    def __init__(self, sim: FurnaceSim, cfg: dict, ts: float = 1.0, window=None):
        self.sim, self.c, self.ts = sim, cfg, ts
        win = window or (lambda s: max(5, int(round(s * ts))))
        self.nw = win(60)                                # 斜率窗 60 s
        self.ns = win(120)                               # 标准差窗 120 s
        self.buf = {h: {k: deque(maxlen=self.ns) for k in ("cot", "feed", "fg")} for h in sim.cfg["hearths"]}
        self.since: float | None = None

    def update(self) -> None:
        v, tm = self.sim.values, self.sim.tm
        ok = True
        for h, b in self.buf.items():
            r = tm.hearth[h]
            b["cot"].append(v[r["cot_avg"]])
            b["feed"].append(v[r["feed_pv"]])
            b["fg"].append(vote([v[t] for t in r["fg_p"]], "low"))
            c, n, k = self.c, self.nw, self.ts
            ok &= (abs(_slope_per_min(b["cot"], n) * k) < c["cot_slope"]
                   and len(b["cot"]) == self.ns and float(np.std(b["cot"])) < c["cot_std"]
                   and abs(_slope_per_min(b["feed"], n) * k) < c["feed_slope"]
                   and abs(_slope_per_min(b["fg"], n) * k) < c["fg_slope"])
        if ok:
            if self.since is None:
                self.since = self.sim.t
        else:
            self.since = None

    @property
    def steady(self) -> bool:
        return self.since is not None and self.sim.t - self.since >= self.c["hold_s"] * self.ts


class CondTracker:
    """通用“条件连续成立”跟踪，返回开始成立时刻。"""

    def __init__(self, fn: Callable[[], bool]):
        self.fn, self.since = fn, None

    def update(self, t: float) -> None:
        if self.fn():
            if self.since is None:
                self.since = t
        else:
            self.since = None

    def held(self, t: float, s: float) -> bool:
        return self.since is not None and t - self.since >= s


@dataclass
class Segment:
    kind: str            # step / loop / round
    code: str            # PREP, 13, A, A#3 ...
    start: float
    end: float | None = None
    parent: str | None = None
    note: str = ""


@dataclass
class _Action:
    due: float
    fn: Callable[[], None]


class OperatorBot:
    SEQUENCE = ["PREP", "13", "A", "17", "18", "B", "19", "C", "D", "21", "DONE"]

    def __init__(self, sim: FurnaceSim, style: Style, *, seed: int = 0, ocfg: dict | None = None,
                 standby_s: float = 1800, post_s: float = 1800, time_scale: float = 1.0, window=None):
        self.sim, self.style = sim, style
        self.o = ocfg or load_operator_config()
        self.ts = float(time_scale)          # 参数组时间比例：所有延时、时间窗、保持时间 × ts
        self.win = window or (lambda s: max(5, int(round(s * self.ts))))
        self.rng = np.random.default_rng(seed + 1000)
        self.tm = sim.tm
        self.H = sim.cfg["hearths"]
        self.standby_s, self.post_s = standby_s, post_s
        self.phase = "STANDBY"
        self.sub = "enter"
        self.queue: list[_Action] = []
        self.segments: list[Segment] = []
        self.steady = SteadyTracker(sim, self.o["steady"], self.ts, self.win)
        self.round: Segment | None = None
        self.round_no = 0
        self.block_seg: Segment | None = None
        self.step_seg: Segment | None = None
        self.wait_until: float = 0.0
        self.done_t: float | None = None
        self.finished = False
        self.mistake_done = False
        self.reworked = False
        self.cond: CondTracker | None = None
        self.last_lit_t: float | None = None
        self.bg = self._build_bg()             # 后台持续跟踪的“完成条件”（与识别口径一致，§7.2）
        self.burner_next: dict[str, float] = {}
        self.events: list[dict] = []
        self._nox_next = 0.0
        self.side: list[_Action] = []          # 不阻塞推进的旁路动作（无关日志、报警确认）
        self._alarms_seen = 0

    # ------------------------------------------------------------ utilities
    def v(self, h: str, role: str) -> float:
        return self.sim.values[self.tm.hearth[h][role]]

    def cmd(self, h: str, role: str) -> float:
        return self.sim.cmd[self.tm.hearth[h][role]]

    @property
    def t(self) -> float:
        return self.sim.t

    def load_pct(self) -> float:
        design = self.sim.m["design_feed_per_hearth"] * len(self.H)
        return sum(self.v(h, "feed_pv") for h in self.H) / design * 100

    def gap(self) -> float:
        return float(self.rng.uniform(*self.o["gap_ab_s"]))

    def schedule(self, delay: float, fn: Callable[[], None]) -> None:
        """delay 按标准时间写；快速参数组下 × ts。"""
        self.queue.append(_Action(self.t + delay * self.ts, fn))

    def schedule_abs(self, delay: float, fn: Callable[[], None]) -> None:
        """delay 已是当前参数组下的时间（如导航建议的动作时刻），不再换算。"""
        self.queue.append(_Action(self.t + delay, fn))

    def per_hearth(self, delay: float, fn: Callable[[str], None]) -> float:
        d = delay
        for h in self.H:
            self.schedule(d, (lambda hh: (lambda: fn(hh)))(h))
            d += self.gap()
        return d

    def write(self, tag: str, value: float, note: str = "", actor: str = "内操", source: str = "DCS") -> None:
        self.sim.write(tag, round(float(value), 3), actor=actor, source=source, note=note)

    def leading(self) -> None:
        """记录主导动作：本轮尚未开始则以此刻为起点（§7.2）。"""
        if self.round is not None and self.round.start is None:
            self.round.start = self.t

    def last_end(self) -> float:
        ends = [x.end for x in self.segments if x.kind != "round" and x.end is not None]
        return max(ends) if ends else self.t

    def open_step(self, code: str) -> None:
        self.step_seg = Segment("step", code, self.last_end())
        self.segments.append(self.step_seg)

    def _build_bg(self) -> dict[str, CondTracker]:
        v, tm, cfg = self.sim.values, self.tm, self.sim.cfg
        coils = [c for h in self.H for c in cfg["coils"][h]]
        feed = [tm.coil[c]["coil_feed"] for c in coils]
        ds = [tm.coil[c]["coil_ds"] for c in coils]
        cots = [tm.coil[c]["coil_cot"] for c in coils]
        nox = tm.furnace["nox"]
        self._hdr = deque(maxlen=self.win(60))
        d17, d19 = self.o["ds_hold"], self.o["ds_after_19"]
        return {
            "13": CondTracker(lambda: all(v[t] > 0.1 for t in feed)),
            "17": CondTracker(lambda: all(abs(v[t] - d17) < 100 for t in ds)),
            "17h": CondTracker(lambda: abs(_slope_per_min(self._hdr, self._hdr.maxlen) * self.ts) < 0.005),
            "19": CondTracker(lambda: all(abs(v[t] - d19) < 100 for t in ds)),
            "21": CondTracker(lambda: max(v[t] for t in cots) - min(v[t] for t in cots) < 8 and v[nox] <= 30),
        }

    def step_end(self, since: float | None) -> float:
        """步的终点 = 完成条件本次开始成立的时刻，但不早于本步起点（§7.2）。"""
        return max(since if since is not None else self.t, self.step_seg.start)

    def close_step(self, end: float) -> None:
        if self.step_seg:
            self.step_seg.end = end
            self.step_seg = None

    # ------------------------------------------------------------------ tick
    def tick(self) -> None:
        """在 sim.step() 之后调用。"""
        if self.finished:
            return
        self.steady.update()
        self._hdr.append(self.sim.values[self.tm.shared["header_p"]])
        for tr in self.bg.values():
            tr.update(self.t)
        self._side_tick()
        for a in [a for a in self.queue if a.due <= self.t]:
            self.queue.remove(a)
            if not self.sim.tripped and not self.sim.partial_tripped:
                a.fn()
        if self.phase == "TRIPPED":
            return self._ph_TRIPPED()
        if self.sim.tripped or self.sim.partial_tripped:
            return self._on_trip()
        self._nox_trim()
        getattr(self, f"_ph_{self.phase}")()

    def _side_tick(self) -> None:
        ack = self.o["alarm_ack_s"]
        while self._alarms_seen < len(self.sim.alarms):
            al = self.sim.alarms[self._alarms_seen]
            self._alarms_seen += 1
            self.side.append(_Action(self.t + self.rng.uniform(*ack), lambda al=al: self.sim.log_only(
                al.tag, "ACK", f"确认报警 {al.type}")))
        for a in [a for a in self.side if a.due <= self.t]:
            self.side.remove(a)
            a.fn()

    def plan_irrelevant(self, horizon_s: float) -> None:
        """在投料期间随机插入少量其他单元操作（演示筛选与“不相关”标注）。"""
        ir = self.o["irrelevant"]
        for _ in range(int(self.rng.integers(*ir["count"]))):
            tag, action, lo, hi, note = ir["pool"][int(self.rng.integers(len(ir["pool"])))]
            old = round(float(self.rng.uniform(lo, hi)), 1)
            new = round(old + float(self.rng.choice([-1, 1])) * (hi - lo) * 0.05, 1)
            self.side.append(_Action(self.t + self.rng.uniform(60, horizon_s), lambda tag=tag, action=action,
                                     note=note, old=old, new=new: self.sim.log_only(tag, action, note, old=old, new=new)))

    def _nox_trim(self) -> None:
        """轮间微调：NOx 偏高时加注氨（不属于主导动作）。"""
        if self.phase in ("STANDBY", "21", "DONE"):
            return
        f = self.tm.furnace
        n = self.o["nox_trim"]
        if self.sim.values[f["nox"]] > n["high"] and self.t >= self._nox_next:
            self.write(f["nh3_sp"], self.sim.cmd[f["nh3_sp"]] + n["step"], "NOx 偏高，加注氨")
            self._nox_next = self.t + n["cooldown_s"] * self.ts

    def _on_trip(self) -> None:
        tr = [x for x in self.sim.trips if x.kind != "cut_nh3"][-1]
        self.events.append({"t": self.t, "kind": "trip", "interlock": tr.interlock, "action": tr.kind})
        for seg in (self.round, self.block_seg, self.step_seg):
            if seg and seg.end is None:
                if seg.start is None:
                    self.segments.remove(seg)
                else:
                    seg.end = self.t
                    seg.note = "trip"
        self.round = self.block_seg = self.step_seg = None
        self.queue.clear()
        self.phase = "TRIPPED"
        self.done_t = self.t

    def _ph_TRIPPED(self) -> None:
        if self.t - self.done_t >= self.post_s:
            self.finished = True

    # ---------------------------------------------------------------- phases
    def _ph_STANDBY(self) -> None:
        if self.t >= self.standby_s:
            self.phase, self.sub = "PREP", "enter"

    def _ph_PREP(self) -> None:
        if self.sub == "enter":
            self.open_step("PREP")
            self.plan_irrelevant(self.o["irrelevant"]["horizon_s"])
            f = self.tm.furnace
            for i, txt in enumerate(["确认炉膛吹扫完成", "确认燃料系统正常", "确认急冷锅炉/汽包液位正常",
                                     "确认 DS 热备 2880 kg/h", "确认原料线排凝完成", "确认联锁投用、无旁路"], 1):
                self.schedule(i * 2, lambda txt=txt: self.sim.log_only(f["mode"], "CONFIRM", f"步序1–12：{txt}"))
            self.schedule(15, lambda: self.write(f["mode"], MODE_RUN, "全炉切运行"))
            self.per_hearth(25, lambda h: self.write(self.tm.hearth[h]["feed_valve"], 1, "开进料切断阀"))
            self.sub = "wait"
        elif not self.queue and self.sim.mode == MODE_RUN and all(self.cmd(h, "feed_valve") for h in self.H):
            self.close_step(self.t)
            self.phase, self.sub = "13", "enter"

    def _ph_13(self) -> None:
        if self.sub == "enter":
            self.open_step("13")
            f0 = self.o["initial_feed"]
            d = self.per_hearth(5, lambda h: self.write(self.tm.hearth[h]["feed_sp"], f0, "通料"))
            hv = self.sim.values[self.tm.shared["hv"]]
            self.per_hearth(d + 20, lambda h: self.write(
                self.tm.hearth[h]["qic_op"], self.cmd(h, "qic_op") + f0 * self.o["initial_fuel_ratio"] / hv,
                "通料后跟燃料"))
            self.sub = "wait"
        elif self.bg["13"].held(self.t, 1) and not self.queue:
            self.close_step(self.step_end(self.bg["13"].since))
            self.phase, self.sub = "A", "enter"

    # ---- generic loop block ----
    def _loop(self, code: str, exit_fn: Callable[[], bool], plan_round: Callable[[], None]) -> None:
        if self.sub == "enter":
            self.block_seg = Segment("loop", code, self.last_end())
            self._exit_seen = False
            self.segments.append(self.block_seg)
            self.round_no = 0
            self.sub = "wait"
            self.wait_until = 0.0
            return
        if self.sub == "acting":
            if self.queue:
                return
            self.sub = "settle"
        if self.sub == "settle":
            self._rework_check()
            # 轮的终点 = 本轮开始之后“重新”成立的稳态（纯滞后期间旧稳态仍成立，不能算）
            r = self.round
            restarted = r.start is not None and self.steady.since is not None and self.steady.since > r.start
            quiet = r.start is not None and self.t - r.start > 600      # 动作太小、稳态未被打破的兜底
            if self.steady.steady and (restarted or quiet):
                r.end = self.steady.since if restarted else self.t
                self.round = None
                self.sub = "wait"
                self.wait_until = self.t + self.style.wait_extra
            return
        # sub == wait：稳态成立后额外等待，再决定下一轮或退出。
        # 稳态期间只要退出条件出现过就算满足（与识别引擎“稳态后任一秒成立”的口径一致）。
        if self.steady.steady and exit_fn():
            self._exit_seen = True
        if not self.steady.steady or self.t < self.wait_until:
            return
        if self._exit_seen:
            end = self.segments[-1].end if self.round_no else self.steady.since
            self.block_seg.end = max(end, self.block_seg.start)
            self.block_seg = None
            nxt = self.SEQUENCE[self.SEQUENCE.index(code) + 1]
            self.phase, self.sub = nxt, "enter"
            return
        self.round_no += 1
        self._exit_seen = False
        self.round = Segment("round", f"{code}#{self.round_no}", None, parent=code)  # start = 首个主导动作
        self.segments.append(self.round)
        plan_round()
        self.sub = "acting"

    def _feed_fuel_round(self, block: str) -> None:
        st = self.style
        target = self.o["blocks"][block]["load_max"] / 100 * self.sim.m["design_feed_per_hearth"]
        step = st.feed_step
        mistake = block == "A" and st.mistake_round == self.round_no and not self.mistake_done
        if mistake:
            step *= st.mistake_factor
            self.mistake_done = True
            self.round.note = f"调过头 ×{st.mistake_factor}"
        step = min(step, self.o["blocks"][block].get("max_step", step))
        cur = self.cmd(self.H[0], "feed_sp")
        new_sp = cur + step if mistake else min(cur + step, target)
        step = new_sp - cur
        hv = self.sim.values[self.tm.shared["hv"]]   # 操作员看得到热值表，但用自己的比例
        dq = step * st.fuel_ratio

        def feed(h):
            self.leading()
            self.write(self.tm.hearth[h]["feed_sp"], new_sp, "提量")

        def fuel(h):
            self.leading()
            dc = self.o["drift"]
            dev = dc["cot_ref"] - self.v(h, "cot_avg")
            corr = st.drift_correct * dev / dc["cot_per_qic"] if abs(dev) > dc["deadband"] else 0.0
            self.write(self.tm.hearth[h]["qic_op"], self.cmd(h, "qic_op") + dq + corr,
                       "跟燃料" + ("（含 COT 修正）" if corr else ""))

        if st.strategy == "feed_first":
            d = self.per_hearth(0, feed)
            d = self.per_hearth(d + st.fuel_delay, fuel)
        else:
            d = self.per_hearth(0, fuel)
            d = self.per_hearth(d + st.fuel_delay, feed)
        self._damper(d + 15)

    def _damper(self, delay: float) -> None:
        def adj(h):
            o2 = self.sim.values[self.tm.furnace["o2"]]
            lo = self.o["o2_low"] if self.style.damper_policy else self.o["o2_force_low"]
            step = self.o["damper_step"] if o2 < lo else (-self.o["damper_step"] if o2 > self.o["o2_high"] else 0)
            if step:
                for d in self.tm.hearth[h]["damper"]:
                    self.write(d, self.sim.cmd[d] + step, "调风门")
        self.per_hearth(delay, adj)

    def _rework_check(self) -> None:
        if self.round and "调过头" in self.round.note and not self.reworked:
            if min(self.v(h, "cot_avg") for h in self.H) < 770:
                self.reworked = True
                back = self.style.feed_step * (self.style.mistake_factor - 1)
                self.per_hearth(5, lambda h: self.write(self.tm.hearth[h]["feed_sp"],
                                                       self.cmd(h, "feed_sp") - back, "返工：COT 过低回减进料"))
                self.events.append({"t": self.t, "kind": "rework"})
                self.sub = "acting"

    def _load_exit(self, block: str) -> Callable[[], bool]:
        lim = self.o["blocks"][block]["load_max"]
        return lambda: self.load_pct() >= lim - 0.5

    def _ph_A(self) -> None:
        self._loop("A", self._load_exit("A"), lambda: self._feed_fuel_round("A"))

    def _ph_B(self) -> None:
        self._loop("B", self._load_exit("B"), lambda: self._feed_fuel_round("B"))

    def _ph_C(self) -> None:
        self._loop("C", self._load_exit("C"), lambda: self._feed_fuel_round("C"))

    # ---- step 17：维持 DS 2880 ----
    def _ph_17(self) -> None:
        if self.sub == "enter":
            self.open_step("17")
            self.sub = "wait"
            return
        a, b = self.bg["17"], self.bg["17h"]
        if a.since is not None and b.held(self.t, 60 * self.ts):
            # done = DS 达标 and hold(总管压力平稳, 60)：边界取两者开始成立时刻的较晚者
            self.close_step(self.step_end(max(a.since, b.since)))
            self.phase, self.sub = "18", "enter"

    # ---- step 18：投用二级喷枪（外操） ----
    def _ph_18(self) -> None:
        n = self.sim.m["burners_per_hearth"]
        if self.sub == "enter":
            self.open_step("18")
            self.per_hearth(10, lambda h: self.write(self.tm.hearth[h]["sec_valve"], 1, "打开二级喷枪切断阀"))
            self.schedule(20, lambda: self.sim.log_only("RADIO", "NOTIFY", "通知外操按点火顺序投用二级喷枪"))
            self.sub = "lighting"
            return
        hv = self.sim.values[self.tm.shared["hv"]]
        k = self.o["burner_fuel_trim_every"]
        for h in self.H:
            if self.sim.lit(h) >= n or self.v(h, "sec_p") < 40:
                continue
            nxt = self.burner_next.setdefault(h, self.t + self.rng.uniform(*self.o["burner_interval_s"]) * self.ts)
            if self.t >= nxt:
                if self.sim.field_light_burner(h):
                    self.last_lit_t = self.t
                    if self.sim.lit(h) % k == 0:
                        trim = k * self.sim.m["burner_heat"]
                        self.schedule(self.rng.uniform(5, 15), lambda h=h, trim=trim: self.write(
                            self.tm.hearth[h]["qic_op"], self.cmd(h, "qic_op") - trim, "随喷枪投用减小底部燃料"))
                self.burner_next[h] = self.t + self.rng.uniform(*self.o["burner_interval_s"]) * self.ts
        if all(self.sim.lit(h) >= n for h in self.H) and not self.queue:
            self.close_step(self.last_lit_t)          # 外操确认 = 最后一支喷枪点燃
            self.phase, self.sub = "B", "enter"

    # ---- step 19：DS 降至 2000 ----
    def _ph_19(self) -> None:
        if self.sub == "enter":
            self.open_step("19")
            ds = self.o["ds_after_19"]
            hv = self.sim.values[self.tm.shared["hv"]]
            qr = self.sim.m["q_req"]
            for h in self.H:
                coils = self.sim.cfg["coils"][h]
                dq = qr["per_ds"] * sum(self.sim.cmd[self.tm.coil[c]["coil_ds_sp"]] - ds for c in coils) / hv
                d = self.gap()
                for c in coils:
                    self.schedule(d, lambda c=c: self.write(self.tm.coil[c]["coil_ds_sp"], ds, "DS 降至 2000"))
                    d += 2
                self.schedule(d + 5, lambda h=h, dq=dq: self.write(
                    self.tm.hearth[h]["qic_op"], self.cmd(h, "qic_op") - dq, "降 DS 后减燃料"))
            self.sub = "wait"
        elif self.bg["19"].held(self.t, 1) and not self.queue:
            self.close_step(self.step_end(self.bg["19"].since))
            self.phase, self.sub = "C", "enter"

    # ---- loop D：调稀释比·升 COT ----
    def _ph_D(self) -> None:
        d = self.o["blocks"]["D"]

        def exit_fn():
            cot_ok = all(self.v(h, "cot_avg") >= d["cot_target"] - 2 for h in self.H)
            ds_ok = all(abs(self.sim.cmd[self.tm.coil[c]["coil_ds_sp"]] - d["ds_target"]) <= 150
                        for h in self.H for c in self.sim.cfg["coils"][h])
            return cot_ok and ds_ok

        def plan():
            hv = self.sim.values[self.tm.shared["hv"]]
            qr, cg = self.sim.m["q_req"], self.sim.m["cot"]["gain"]
            ncoil = len(self.sim.cfg["coils"][self.H[0]])
            dly = 0.0
            for h in self.H:
                coils = self.sim.cfg["coils"][h]
                cur_ds = self.sim.cmd[self.tm.coil[coils[0]]["coil_ds_sp"]]
                ds_step = min(d["ds_step"], max(0.0, cur_ds - d["ds_target"]))
                gain_ds = cg * qr["per_ds"] * ncoil * ds_step
                rise = min(self.style.cot_step, d["cot_target"] + 1 - self.v(h, "cot_avg"))
                dq = max(0.3, (rise - gain_ds) / (cg * hv))

                def cot_up(h=h, dq=dq):
                    self.leading()
                    self.write(self.tm.hearth[h]["qic_op"], self.cmd(h, "qic_op") + dq, "升 COT")
                self.schedule(dly, cot_up)
                if ds_step > 0:
                    dd = dly + self.rng.uniform(10, 30)
                    for c in coils:
                        self.schedule(dd, lambda c=c, v=cur_ds - ds_step: self.write(
                            self.tm.coil[c]["coil_ds_sp"], v, "调稀释比"))
                        dd += 2
                dly += self.gap()

        self._loop("D", exit_fn, plan)

    # ---- step 21：调偏差·控 NOx ----
    def _ph_21(self) -> None:
        if self.sub == "enter":
            self.open_step("21")
            s = self.o["step21"]
            self.per_hearth(10, lambda h: self.write(self.tm.hearth[h]["tdic"], s["tdic"], "调 TDIC 缩小偏差"))
            nx = self.sim.m["nox"]
            q = np.mean([self.sim.values[f"SIM.{h}.Q"] for h in self.H])  # 操作员按经验估注氨量
            nh3 = round((nx["base"] + nx["per_q"] * q - s["nox_target"]) / -nx["per_nh3"], 1)
            self.schedule(30, lambda: self.write(self.tm.furnace["nh3_sp"], nh3, "调注氨控 NOx"))
            self.sub = "wait"
        elif self.bg["21"].held(self.t, 30 * self.ts) and not self.queue:
            self.close_step(self.step_end(self.bg["21"].since))
            self.phase = "DONE"
            self.done_t = self.t

    def _ph_DONE(self) -> None:
        if self.t - self.done_t >= self.post_s:
            self.finished = True

    # ------------------------------------------------------------- results
    def truth(self) -> list[dict]:
        ts0 = self.sim.start_ts
        from datetime import timedelta
        out = []
        for s in self.segments:
            d = asdict(s)
            d["start_ts"] = ts0 + timedelta(seconds=s.start) if s.start is not None else None
            d["end_ts"] = ts0 + timedelta(seconds=s.end) if s.end is not None else None
            out.append(d)
        return out


def run_batch(sim: FurnaceSim, bot: OperatorBot, max_s: float = 6 * 3600) -> None:
    while not bot.finished and sim.t < max_s:
        sim.step()
        bot.tick()
