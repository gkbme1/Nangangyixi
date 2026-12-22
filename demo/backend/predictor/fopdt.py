"""FOPDT predictor (开发说明 §9.4).

Same structure as the simulator, parameters deliberately off (config/online.yaml
predictor.perturb), and it only sees measured values: the starting point is
the current measurements, assumed to be at steady state (suggestions are only
made at steady state). Changes are applied incrementally on top of it.

Interface kept small so it can be replaced by a trained time-series model (§13).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path

import numpy as np
import yaml

from ..sim.config import load_sim_config

ONLINE_CFG = Path(__file__).resolve().parents[2] / "config" / "online.yaml"


@lru_cache(maxsize=1)
def online_config() -> dict:
    with open(ONLINE_CFG, encoding="utf-8") as f:
        return yaml.safe_load(f)


@dataclass
class HearthState:
    feed_pv: float
    feed_sp: float
    qic_op: float
    cot: float
    fg_p: float
    feed_p: float
    ds_total: float


@dataclass
class State:
    hearths: dict[str, HearthState]
    header: float
    hv: float


@dataclass
class Action:
    t: float                 # 相对现在的秒数
    hearth: str
    role: str                # feed_sp / qic_op / ds_total / damper（damper 不影响预测量）
    value: float             # 绝对目标值


@dataclass
class Prediction:
    t: list[float]
    hearths: dict[str, dict[str, list[float]]]
    header: list[float]
    settle_s: float | None = None
    meta: dict = field(default_factory=dict)

    def to_dict(self, every: int = 5) -> dict:
        r = lambda xs: [round(float(x), 3) for x in xs[::every]]
        return {"t": self.t[::every], "header": r(self.header), "settle_s": self.settle_s,
                "hearths": {h: {k: r(v) for k, v in d.items()} for h, d in self.hearths.items()}}


class Predictor:
    def __init__(self, sim_cfg: dict | None = None, cfg: dict | None = None):
        m = (sim_cfg or load_sim_config())["model"]
        c = cfg or online_config()["predictor"]
        p = c["perturb"]
        self.horizon = int(c["horizon_s"])
        self.cot_gain = m["cot"]["gain"] * p["cot_gain"]
        self.cot_tau = m["cot"]["tau"] * p["cot_tau"]
        self.cot_dead = int(round(m["cot"]["dead_s"] * p["cot_dead"]))
        self.per_feed = m["q_req"]["per_feed"]
        self.per_ds = m["q_req"]["per_ds"]
        self.feed_tau = m["feed_tau"] * p["feed_tau"]
        self.fg_gain = m["fg_gain"]
        self.fg_tau = m["fg_tau"] * p["fg_tau"]
        self.h_gain = m["header"]["gain"] * p["header_gain"]
        self.h_tau = m["header"]["tau"] * p["header_tau"]
        self.feed_p_drop = m["feed_p_drop"]
        self.design_per_hearth = m["design_feed_per_hearth"]

    def run(self, st: State, actions: list[Action], horizon: int | None = None) -> Prediction:
        n = int(horizon or self.horizon)
        acts = sorted(actions, key=lambda a: a.t)
        H = list(st.hearths)
        cmd = {h: {"feed_sp": s.feed_sp, "qic_op": s.qic_op, "ds_total": s.ds_total} for h, s in st.hearths.items()}
        feed = {h: s.feed_pv for h, s in st.hearths.items()}
        fg = {h: s.fg_p for h, s in st.hearths.items()}
        cot = {h: s.cot for h, s in st.hearths.items()}
        buf = {h: deque([s.cot] * max(1, self.cot_dead), maxlen=max(1, self.cot_dead)) for h, s in st.hearths.items()}
        dev, prev_tot = 0.0, sum(feed.values())
        out = {h: {"cot": [], "fg_p": [], "feed_p": [], "feed_pv": []} for h in H}
        header = []
        ai = 0
        for t in range(n + 1):
            while ai < len(acts) and acts[ai].t <= t:
                a = acts[ai]
                if a.role in cmd[a.hearth]:
                    cmd[a.hearth][a.role] = a.value
                ai += 1
            for h in H:
                s0 = st.hearths[h]
                feed[h] += (cmd[h]["feed_sp"] - feed[h]) / self.feed_tau
                fg[h] += (s0.fg_p + self.fg_gain * (cmd[h]["qic_op"] - s0.qic_op) - fg[h]) / self.fg_tau
                dq = st.hv * (cmd[h]["qic_op"] - s0.qic_op)
                dreq = self.per_feed * (feed[h] - s0.feed_pv) + self.per_ds * (cmd[h]["ds_total"] - s0.ds_total)
                cot_ss = s0.cot + self.cot_gain * (dq - dreq)
                delayed = buf[h][0]
                buf[h].append(cot_ss)
                cot[h] += (delayed - cot[h]) / self.cot_tau
            tot = sum(feed.values())
            dev += -self.h_gain * (tot - prev_tot) * 60.0 / 60.0 - dev / self.h_tau
            prev_tot = tot
            hp = st.header + dev
            header.append(hp)
            for h in H:
                s0 = st.hearths[h]
                out[h]["cot"].append(cot[h])
                out[h]["fg_p"].append(fg[h])
                out[h]["feed_pv"].append(feed[h])
                out[h]["feed_p"].append(s0.feed_p + dev - self.feed_p_drop * (feed[h] - s0.feed_pv) / self.design_per_hearth)
        last_act = acts[-1].t if acts else 0
        settle = None
        for t in range(int(last_act) + self.cot_dead, n - 30):
            if all(abs(out[h]["cot"][t + 30] - out[h]["cot"][t]) < 0.25 for h in H):
                settle = float(t)
                break
        return Prediction(list(range(n + 1)), out, header, settle)
