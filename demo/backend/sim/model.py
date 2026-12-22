"""F-001 cracking-furnace simulator (开发说明 §3).

All tags come from the TagMap built from config/sim.yaml; the code only uses
roles. One call to ``step()`` advances the plant by ``dt`` (1 s) of simulated
time. Operator actions go through ``write()`` / ``field_light_burner()`` and
are recorded in ``op_log``; interlocks and alarms are evaluated each step.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta
from typing import Any

import numpy as np

from .config import TagMap, build_tagmap, load_sim_config

MODE_STANDBY, MODE_RUN, MODE_TRIPPED = 0, 1, 2


@dataclass
class OpLogEntry:
    ts: datetime
    tag: str
    action: str          # SP/OP/MODE/OPEN/CLOSE
    old_value: float | None
    new_value: float | None
    actor: str           # 内操/外操/SIS
    source: str          # DCS/现场/SIS
    note: str = ""


@dataclass
class AlarmRecord:
    tag: str
    type: str            # H/L
    limit: float
    ts_on: datetime
    value: float
    ts_off: datetime | None = None


@dataclass
class TripRecord:
    ts: datetime
    interlock: str
    code: int
    name: str
    kind: str            # full/partial/cut_nh3
    value: float
    first_out: bool


def vote(values: list[float], kind: str) -> float:
    """三取二表决：low/high 都等价于取中值（第二个越限的测点）。"""
    v = sorted(values)
    return v[len(v) // 2]


def _group_prefix(tags: list[str]) -> str:
    p = tags[0]
    for t in tags[1:]:
        while not t.startswith(p):
            p = p[:-1]
    return p + "*"


@dataclass
class _Hearth:
    feed_pv: float = 0.0
    fg: float = 0.0
    sec_p: float = 0.0
    lit: int = 0
    cot_true: float = 790.0
    cot_buf: deque = field(default_factory=deque)
    o2: float = 2.5
    draft: float = -29.0
    q: float = 30.0
    q_req: float = 30.0
    feed_cut: bool = False
    damper_hist: deque = field(default_factory=lambda: deque(maxlen=61))


class FurnaceSim:
    def __init__(self, cfg: dict | None = None, *, hv: float = 1.0, header_base: float | None = None,
                 qic_mode: int | None = None, seed: int = 0, start_ts: datetime | None = None, record: bool = True):
        self.cfg = cfg or load_sim_config()
        self.m = self.cfg["model"]
        self.tm: TagMap = build_tagmap(self.cfg)
        self.rng = np.random.default_rng(seed)
        self.rng_meas = np.random.default_rng(seed + 10007)   # 后加的测量噪声单独取数，不改变原有随机序列（历史数据不变）
        self.dt = float(self.cfg["dt"])
        self.t = 0.0
        self.start_ts = start_ts or datetime(2026, 1, 1, 8, 0, 0)
        self.hv = hv
        self.header_base = header_base if header_base is not None else self.m["header"]["base"]
        self.record = record

        self.op_log: list[OpLogEntry] = []
        self.alarms: list[AlarmRecord] = []
        self.trips: list[TripRecord] = []
        self.values: dict[str, float] = {}
        self.quality: dict[str, int] = {}
        self._bad: set[str] = set()
        self._hist: dict[str, list[float]] = {}
        self._hist_t: list[float] = []
        self._active_alarms: dict[tuple[str, str], AlarmRecord] = {}
        self._ilk_timer: dict[tuple[str, Any], float] = {}
        self._nh3_cut = False
        self.first_out: int = 0
        self.partial_tripped = False

        # ---- writable command values (tag -> value) ----
        self.cmd: dict[str, float] = {}
        self._writable_action: dict[str, str] = {}
        for tag, (scope, key, role) in self.tm.index.items():
            if role in self.cfg["writable"]:
                self._writable_action[tag] = self.cfg["writable"][role]

        # ---- internal state ----
        self.H: dict[str, _Hearth] = {h: _Hearth() for h in self.cfg["hearths"]}
        self.ds: dict[int, float] = {}
        self.coil_dev: dict[int, float] = {}
        self.coil_bias: dict[int, float] = {}
        self.header_dev = 0.0
        self.prev_ftot = 0.0
        self.vhs = 0.0
        self.vhs_bump = 0.0
        self.drum_dev = 0.0
        self.scr = 0.0
        self.nox = 0.0
        self.nh3 = 0.0
        self.crossover = 0.0
        self.bfw = 0.0
        self.e001 = 0.0
        self.m001 = 0.0
        self._frozen: dict[str, float] = {}
        self._init_hot_standby(int(self.cfg.get("qic_mode_default", 1)) if qic_mode is None else qic_mode)
        self._publish()

    # ------------------------------------------------------------------ setup
    def _init_hot_standby(self, qic_mode: int) -> None:
        m, tm = self.m, self.tm
        qr = m["q_req"]
        ds0 = m["ds_hot_standby"]
        q0 = qr["base"]                              # 热备：Q = Q_req = 30
        qic0 = q0 / self.hv
        damper0 = m["o2"]["req_base"] + m["o2"]["req_per_q"] * q0
        self.cmd[tm.furnace["mode"]] = MODE_STANDBY
        self.cmd[tm.furnace["nh3_sp"]] = m["nh3_hot_standby"]
        for h, st in self.H.items():
            r = tm.hearth[h]
            self.cmd[r["feed_sp"]] = 0.0
            self.cmd[r["qic_op"]] = round(qic0, 2)
            self.cmd[r["qic_mode"]] = qic_mode
            self.cmd[r["sec_valve"]] = 0
            self.cmd[r["feed_valve"]] = 0
            self.cmd[r["tdic"]] = 0.0
            for d in r["damper"]:
                self.cmd[d] = round(damper0, 1)
            st.fg = m["fg_gain"] * qic0
            st.q = q0
            st.q_req = q0
            st.cot_true = m["cot"]["base"]
            nd = max(1, int(round(m["cot"]["dead_s"] / self.dt)))
            st.cot_buf = deque([st.cot_true] * nd, maxlen=nd)
            st.o2 = m["o2"]["base"]
            st.draft = m["draft"]["base"] + m["draft"]["gain"] * (damper0 - m["draft"]["ref"])
            nw = max(2, int(round(m["vhs"].get("damper_window_s", 60) / self.dt)) + 1)
            st.damper_hist = deque([damper0] * nw, maxlen=nw)
            biases = self.rng.uniform(-m["cot"]["coil_bias_max"], m["cot"]["coil_bias_max"],
                                      len(self.cfg["coils"][h]))
            biases -= biases.mean()
            for c, b in zip(self.cfg["coils"][h], biases):
                self.cmd[tm.coil[c]["coil_ds_sp"]] = ds0
                self.ds[c] = ds0
                self.coil_dev[c] = self.rng.uniform(-m["coil_feed_dev"], m["coil_feed_dev"])
                self.coil_bias[c] = float(b)
        self.vhs = m["vhs"]["base"] + m["vhs"]["per_q"] * q0
        self.scr = m["scr"]["base"] + m["scr"]["per_q"] * q0
        self.nh3 = m["nh3_hot_standby"]
        self.nox = m["nox"]["base"] + m["nox"]["per_q"] * q0 + m["nox"]["per_nh3"] * self.nh3
        self.crossover = m["cot"]["base"] + m["crossover"]["cot_offset"]
        self.bfw = m["bfw"]["base"] + m["bfw"]["per_q"] * q0
        self.e001 = m["e001_out"]["base"]
        self.m001 = m["m001_out"]["base"]

    # --------------------------------------------------------------- helpers
    @property
    def ts(self) -> datetime:
        return self.start_ts + timedelta(seconds=self.t)

    def read(self, tag: str) -> float:
        return self.values[tag]

    def snapshot(self) -> dict[str, float]:
        return dict(self.values)

    @property
    def mode(self) -> int:
        return int(self.cmd[self.tm.furnace["mode"]])

    @property
    def tripped(self) -> bool:
        return self.mode == MODE_TRIPPED

    def write(self, tag: str, value: float, actor: str = "内操", source: str = "DCS", note: str = "") -> None:
        if tag not in self._writable_action:
            raise KeyError(f"{tag} 不是可写位号")
        if self.tripped and actor != "SIS" and value and tag != self.tm.furnace["mode"]:
            # 停车后只允许复位操作；Demo 中简单忽略
            pass
        old = self.cmd[tag]
        if old == value:
            return
        self.cmd[tag] = value
        action = self._writable_action[tag]
        if action == "VALVE":
            action = "OPEN" if value else "CLOSE"
        self.op_log.append(OpLogEntry(self.ts, tag, action, old, value, actor, source, note))

    def log_only(self, tag: str, action: str, note: str, actor: str = "内操", source: str = "DCS",
                 old: float | None = None, new: float | None = None) -> None:
        """写一条不改变模拟状态的日志（步序 1–12 确认、无关操作、报警确认等）。"""
        self.op_log.append(OpLogEntry(self.ts, tag, action, old, new, actor, source, note))

    def field_light_burner(self, h: str, actor: str = "外操") -> bool:
        st = self.H[h]
        r = self.tm.hearth[h]
        if not self.cmd[r["sec_valve"]] or st.sec_p < 40 or st.lit >= self.m["burners_per_hearth"]:
            return False
        st.lit += 1
        # 现场日志：在线模式下导航系统看不到（source=现场）
        self.op_log.append(OpLogEntry(self.ts, f"BURNER-{self.cfg['pfx']}{h}{st.lit:02d}", "OPEN",
                                      0, 1, actor, "现场", "点燃二级喷枪"))
        return True

    def set_hv(self, hv: float) -> None:
        self.hv = hv

    def inject_bad(self, tag: str, on: bool = True) -> None:
        (self._bad.add if on else self._bad.discard)(tag)

    def inject(self, tag: str, kind: str | None) -> None:
        """数据异常注入（演示用）：bad = 坏值（DCS 显示 NaN），frozen = 断数（数值冻结不再刷新），None = 恢复。"""
        if tag not in self.values:
            raise KeyError(f"无此位号 {tag}")
        self._bad.discard(tag)
        self._frozen.pop(tag, None)
        if kind == "bad":
            self._bad.add(tag)
        elif kind == "frozen":
            self._frozen[tag] = self.values[tag]
        elif kind is not None:
            raise ValueError(f"未知注入类型 {kind}")
        self._publish()

    @property
    def injected(self) -> dict[str, str]:
        return {**{t: "bad" for t in self._bad}, **{t: "frozen" for t in self._frozen}}

    def lit(self, h: str) -> int:
        return self.H[h].lit

    # -------------------------------------------------------------- dynamics
    def step(self) -> None:
        m, tm, dt = self.m, self.tm, self.dt
        run = self.mode == MODE_RUN
        ftot = 0.0
        q_list = []
        for h, st in self.H.items():
            r = tm.hearth[h]
            # 进料
            feeding = run and self.cmd[r["feed_valve"]] and not st.feed_cut
            target = self.cmd[r["feed_sp"]] if feeding else 0.0
            st.feed_pv += (target - st.feed_pv) * dt / m["feed_tau"]
            ftot += st.feed_pv
            # DS
            for c in self.cfg["coils"][h]:
                self.ds[c] += (self.cmd[tm.coil[c]["coil_ds_sp"]] - self.ds[c]) * dt / m["ds_tau"]
            ds_total = sum(self.ds[c] for c in self.cfg["coils"][h])
            # 燃料
            qic = 0.0 if self.tripped else self.cmd[r["qic_op"]]
            st.fg += (m["fg_gain"] * qic - st.fg) * dt / m["fg_tau"]
            sec_open = bool(self.cmd[r["sec_valve"]]) and not self.tripped
            st.sec_p += ((m["sec_p_open"] if sec_open else 0.0) - st.sec_p) * dt / m["sec_p_tau"]
            if not sec_open:
                st.lit = 0
            # 热量平衡
            st.q = self.hv * (qic + m["burner_heat"] * st.lit)
            qr = m["q_req"]
            st.q_req = qr["base"] + qr["per_feed"] * st.feed_pv + qr["per_ds"] * (ds_total - qr["ds_ref"])
            cot_ss = m["cot"]["base"] + m["cot"]["gain"] * (st.q - st.q_req)
            delayed = st.cot_buf[0]
            st.cot_buf.append(cot_ss)
            st.cot_true += (delayed - st.cot_true) * dt / m["cot"]["tau"]
            # 风门 / 氧含量 / 负压
            damper = float(np.mean([self.cmd[d] for d in r["damper"]]))
            st.damper_hist.append(damper)
            o2 = m["o2"]
            o2_t = o2["base"] + o2["gain"] * (damper - (o2["req_base"] + o2["req_per_q"] * st.q))
            st.o2 += (o2_t - st.o2) * dt / o2["tau"]
            dr = m["draft"]
            st.draft += (dr["base"] + dr["gain"] * (damper - dr["ref"]) - st.draft) * dt / dr["tau"]
            q_list.append(st.q)

        qm = float(np.mean(q_list))
        # 原料总管压力：与 F-001 进料变化率耦合
        hd = m["header"]
        rate_min = (ftot - self.prev_ftot) / dt * 60.0        # t/h/min
        self.prev_ftot = ftot
        self.header_dev += dt * (-hd["gain"] * rate_min / 60.0 - self.header_dev / hd["tau"])
        # 超高压蒸汽温度
        vh = m["vhs"]
        damper_rate = max(abs(st.damper_hist[-1] - st.damper_hist[0]) for st in self.H.values())
        bump_t = vh["bump"] if damper_rate > vh["damper_rate_lim"] else 0.0
        self.vhs_bump += (bump_t - self.vhs_bump) * dt / vh["tau"]
        self.vhs += (vh["base"] + vh["per_q"] * qm + self.vhs_bump - self.vhs) * dt / vh["tau"]
        # 汽包液位
        dm = m["drum"]
        drum_t = float(np.clip(dm["per_rate"] * rate_min, -dm["max_dev"], dm["max_dev"]))
        self.drum_dev += (drum_t - self.drum_dev) * dt / dm["tau"]
        # SCR / 注氨 / NOx
        sc = m["scr"]
        self.scr += (sc["base"] + sc["per_q"] * qm - self.scr) * dt / sc["tau"]
        nh3_sp = 0.0 if self._nh3_cut else self.cmd[tm.furnace["nh3_sp"]]
        self.nh3 += (nh3_sp - self.nh3) * dt / m["nh3_tau"]
        nx = m["nox"]
        nox_t = max(0.0, nx["base"] + nx["per_q"] * qm + nx["per_nh3"] * self.nh3)
        self.nox += (nox_t - self.nox) * dt / nx["tau"]
        # 横跨段温度 / 锅炉给水 / E-001M / M-001 出口
        cot_m = float(np.mean([st.cot_true for st in self.H.values()]))
        cx = m["crossover"]
        self.crossover += (cot_m + cx["cot_offset"] - self.crossover) * dt / cx["tau"]
        bw = m["bfw"]
        self.bfw += (bw["base"] + bw["per_q"] * qm + bw["per_feed"] * ftot - self.bfw) * dt / bw["tau"]
        for attr, key in (("e001", "e001_out"), ("m001", "m001_out")):
            p = m[key]
            tgt = p["base"] + p["per_feed"] * ftot + p["per_cot"] * (cot_m - m["cot"]["base"])
            setattr(self, attr, getattr(self, attr) + (tgt - getattr(self, attr)) * dt / p["tau"])

        self.t += dt
        self._publish()
        self._eval_interlocks()
        self._eval_alarms()
        if self.record:
            self._record()

    # --------------------------------------------------------------- publish
    def _publish(self) -> None:
        m, tm, rng = self.m, self.tm, self.rng
        v = self.values
        n = m["meas_noise"]
        f = tm.furnace
        v[f["mode"]] = self.cmd[f["mode"]]
        v[f["trip_first"]] = self.first_out
        v[f["o2"]] = float(np.mean([s.o2 for s in self.H.values()])) + rng.normal(0, 0.02)
        v[f["draft"]] = float(np.mean([s.draft for s in self.H.values()])) + rng.normal(0, 0.3)
        v[f["nox"]] = self.nox + rng.normal(0, 0.2)
        v[f["nh3_sp"]] = self.cmd[f["nh3_sp"]]
        v[f["nh3"]] = self.nh3
        for t in f["vhs"]:
            v[t] = self.vhs + rng.normal(0, 0.3)
        for t in f["drum"]:
            v[t] = m["drum"]["base"] + self.drum_dev + rng.normal(0, m["drum"]["noise"])
        for t in f["scr"]:
            v[t] = self.scr + rng.normal(0, 0.5)
        for t in f["pilot_p"]:
            v[t] = m["pilot_p"]["base"] + rng.normal(0, m["pilot_p"]["noise"])
        v[f["crossover"]] = self.crossover + rng.normal(0, m["crossover"]["noise"])
        for t in f["bfw"]:
            v[t] = self.bfw + rng.normal(0, m["bfw"]["noise"])
        for t in f["e001_out"]:
            v[t] = self.e001 + rng.normal(0, m["e001_out"]["noise"])
        for t in f["m001_out"]:
            v[t] = self.m001 + rng.normal(0, m["m001_out"]["noise"])
        header = self.header_base + self.header_dev
        v[tm.shared["header_p"]] = header + rng.normal(0, m["header"]["noise"])
        v[tm.shared["hv"]] = self.hv
        for t in tm.affected["feed_p"]:
            v[t] = header - m["other_drop"] + rng.normal(0, n)
        v[tm.affected["mode"]] = MODE_RUN
        for h, st in self.H.items():
            r = tm.hearth[h]
            for role in ("feed_sp", "qic_op", "qic_mode", "sec_valve", "feed_valve", "tdic"):
                v[r[role]] = self.cmd[r[role]]
            for d in r["damper"]:
                v[d] = self.cmd[d]
            v[r["feed_pv"]] = max(0.0, st.feed_pv + rng.normal(0, 0.01))
            v[r["cot_avg"]] = st.cot_true + rng.normal(0, m["cot"]["noise"])
            for t in r["fg_p"]:
                v[t] = st.fg + rng.normal(0, 0.2)
            v[r["sec_p"]] = st.sec_p
            for t in r["feed_p"]:
                v[t] = header - m["feed_p_drop"] * st.feed_pv / m["design_feed_per_hearth"] + rng.normal(0, n)
            tdic = self.cmd[r["tdic"]] / 100.0
            ncoil = len(self.cfg["coils"][h])
            for c in self.cfg["coils"][h]:
                cr = tm.coil[c]
                v[cr["coil_feed"]] = max(0.0, st.feed_pv / ncoil * (1 + self.coil_dev[c])
                                         + (self.rng_meas.normal(0, m.get("coil_feed_noise", 0.0)) if st.feed_pv > 0 else 0.0))
                v[cr["coil_ds_sp"]] = self.cmd[cr["coil_ds_sp"]]
                v[cr["coil_ds"]] = self.ds[c] + rng.normal(0, 2.0)
                v[cr["coil_cot"]] = st.cot_true + self.coil_bias[c] * (1 - tdic) + rng.normal(0, m["cot"]["noise"])
            # 内部真值（不是 DCS 位号，仅供画图/验证）
            v[f"SIM.{h}.lit"] = st.lit
            v[f"SIM.{h}.Q"] = st.q
            v[f"SIM.{h}.Qreq"] = st.q_req
            v[f"SIM.{h}.cot_true"] = st.cot_true
        self.true_values = {t: v[t] for t in (*self._bad, *self._frozen)}      # 真值（仅供验证）
        for t, x in self._frozen.items():
            v[t] = x
        for t in self._bad:
            v[t] = float("nan")
        for t in v:
            self.quality[t] = 1 if t in self._bad else 0

    def _val(self, tag: str) -> float:
        return float("nan") if tag in self._bad else self.values[tag]

    def _requires_ok(self, req: dict | None) -> bool:
        """组合条件（如常明线压力低低须横跨段温度 < 650 ℃ 才动作）。"""
        if not req:
            return True
        scope, role = req["role"].split(".")
        tags = self.tm.furnace[role]
        x = float(np.median([self.values[t] for t in (tags if isinstance(tags, list) else [tags])]))
        return x < req["value"] if req["op"] == "lt" else x > req["value"]

    # ------------------------------------------------------------ interlocks
    def _groups(self, spec: str) -> list[tuple[Any, list[str]]]:
        scope, role = spec.split(".")
        if scope == "hearth":
            return [(h, self.tm.hearth[h][role]) for h in self.cfg["hearths"]]
        tags = self.tm.furnace[role]
        return [(None, tags if isinstance(tags, list) else [tags])]

    def _voted(self, tags: list[str], kind: str, op: str) -> float:
        vals = []
        for t in tags:
            x = self._val(t)
            if np.isnan(x):                    # 坏值按越限处理（故障安全）
                x = -1e9 if op == "le" else 1e9
            vals.append(x)
        return vote(vals, kind)

    def _eval_interlocks(self) -> None:
        for ilk in self.cfg["interlocks"]:
            for key, tags in self._groups(ilk["group"]):
                val = self._voted(tags, ilk["vote"], ilk["op"])
                beyond = (val <= ilk["limit"] if ilk["op"] == "le" else val >= ilk["limit"]) and self._requires_ok(ilk.get("requires"))
                k = (ilk["id"], key)
                is_nh3 = ilk["action"] == "cut_nh3"
                armed = is_nh3 or (self.mode == MODE_RUN)
                if beyond and armed:
                    self._ilk_timer[k] = self._ilk_timer.get(k, 0.0) + self.dt
                    if self._ilk_timer[k] >= ilk["delay_s"] + (self.dt if ilk["delay_s"] else 0):
                        self._trip(ilk, key, val)
                else:
                    self._ilk_timer[k] = 0.0
                    if is_nh3 and self._nh3_cut and not beyond:
                        self._nh3_cut = False

    def _trip(self, ilk: dict, key: Any, val: float) -> None:
        action = ilk["action"]
        if isinstance(action, dict):
            role_v = [self.cmd[self.tm.hearth[h][action["if_role"]]] for h in self.cfg["hearths"]]
            action = action["then"] if all(x == action["eq"] for x in role_v) else action["else"]
        if action == "cut_nh3":
            if not self._nh3_cut:
                self._nh3_cut = True
                self.trips.append(TripRecord(self.ts, ilk["id"], ilk["code"], ilk["name"], "cut_nh3", val, False))
            return
        if self.tripped or (action == "partial" and self.partial_tripped):
            return
        if action == "partial":
            self.partial_tripped = True
        first = self.first_out == 0
        if first:
            self.first_out = ilk["code"]
        self.trips.append(TripRecord(self.ts, ilk["id"], ilk["code"], ilk["name"], action, val, first))
        tm = self.tm
        for h, st in self.H.items():
            r = tm.hearth[h]
            st.feed_cut = True
            self.write(r["feed_valve"], 0, actor="SIS", source="SIS", note=f"{ilk['name']}联锁")
            self.write(r["sec_valve"], 0, actor="SIS", source="SIS", note=f"{ilk['name']}联锁")
            if action == "partial":
                self.write(r["qic_op"], round(self.m["q_req"]["base"] / self.hv, 2), actor="SIS",
                           source="SIS", note="部分停车：底部热量回热备")
        if action == "full":
            self.write(tm.furnace["mode"], MODE_TRIPPED, actor="SIS", source="SIS", note=f"全炉停车：{ilk['name']}")

    # ---------------------------------------------------------------- alarms
    def _eval_alarms(self) -> None:
        db = self.cfg["alarm_deadband"]
        for a in self.cfg["alarms"]:
            scope, role = a["tag_role"].split(".")
            if scope == "hearth":
                items = [self.tm.hearth[h][role] for h in self.cfg["hearths"]]
            else:
                items = [self.tm.furnace[role]]
            for tags in items:
                if isinstance(tags, list):
                    name, val = _group_prefix(tags), vote([self.values[t] for t in tags], a.get("vote", "low"))
                else:
                    name, val = tags, self.values[tags]
                key = (name, a["type"])
                lim = a["limit"]
                on = val < lim if a["type"] == "L" else val > lim
                active = self._active_alarms.get(key)
                if on and not active:
                    rec = AlarmRecord(name, a["type"], lim, self.ts, round(val, 3))
                    self.alarms.append(rec)
                    self._active_alarms[key] = rec
                elif active:
                    clear = val > lim * (1 + db) if a["type"] == "L" else val < lim * (1 - db)
                    if clear:
                        active.ts_off = self.ts
                        del self._active_alarms[key]

    # -------------------------------------------------------------- recorder
    def _record(self) -> None:
        self._hist_t.append(self.t)
        for k, x in self.values.items():
            self._hist.setdefault(k, []).append(float(x))

    def history(self):
        import pandas as pd
        df = pd.DataFrame(self._hist)
        df.index = [self.start_ts + timedelta(seconds=s) for s in self._hist_t]
        df.index.name = "ts"
        return df

    def op_log_frame(self):
        import pandas as pd
        return pd.DataFrame([asdict(e) for e in self.op_log])

    def alarm_frame(self):
        import pandas as pd
        return pd.DataFrame([asdict(a) for a in self.alarms])
