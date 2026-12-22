"""Constraint monitor (开发说明 §7.4, §9.6) and prediction check.

Everything comes from ontology Constraint objects: input navigation
expression, vote, op, limit, warn, delay, consequence expression, for_each
(cross-furnace via `supplies`), applies_to (process limits per SFC element).
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from typing import Any

import numpy as np

from ..engine.expr import Engine, ExprError, Sig
from ..ontology.model import Ontology
from ..predictor.fopdt import Prediction


@dataclass
class Group:
    cid: str
    label: str                       # 炉膛 A / B、F-002、全炉
    scope: str                       # 绑定对象 id
    binding: dict
    keys: list[str]
    hist: deque = field(default_factory=lambda: deque(maxlen=600))


def _vote(vals: list[float], kind: str | None) -> float:
    a = np.array([v for v in vals if v is not None and not np.isnan(v)], dtype=float)
    if not len(a):
        return float("nan")
    if kind in ("low", "high") and len(a) >= 3:
        return float(np.median(a))
    return float(a.min() if kind == "low" else a.max() if kind == "high" else a.mean())


class Monitor:
    def __init__(self, onto: Ontology, eng: Engine, cfg: dict):
        self.o, self.e, self.cfg = onto, eng, cfg
        self.groups: list[Group] = []
        self.attrs: dict[str, dict] = {}
        self._beyond_since: dict[tuple, float] = {}
        for c in onto.by_type("Constraint"):
            a = dict(c.attrs)
            lbf = a.get("limit_by_furnace") or {}
            if eng.fid in lbf:                      # 按炉号的限值（如 F-002 底部燃料气压力低低 10 kPa，待核实）
                a["limit_default"], a["limit"] = a["limit"], lbf[eng.fid]
            self.attrs[c.id] = a
            if "for_each" in a:
                for k in eng.eval(a["for_each"]).ids:
                    self._add(c.id, onto[k].name or k, k, {"k": k}, a["input"])
            elif a["input"].startswith("h."):
                for h in eng.hearths:
                    self._add(c.id, f"炉膛 {onto[h].attrs['hearth']}", h, {"h": h}, a["input"])
            else:
                self._add(c.id, "全炉", eng.fid, {}, a["input"])

    def _add(self, cid, label, scope, binding, expr):
        r = self.e.eval(expr, binding)
        if not isinstance(r, Sig):
            raise ExprError(f"{cid} 的 input 不是信号")
        self.groups.append(Group(cid, label, scope, binding, r.keys))

    # ---------------------------------------------------------------- level
    @staticmethod
    def margin(a: dict, v: float) -> float | None:
        op, lim = a["op"], a["limit"]
        if op == "le":
            return v - lim
        if op == "ge":
            return lim - v
        if op == "le_ok":
            return lim - v
        if op == "range":
            return min(v - lim[0], lim[1] - v)
        return None

    @staticmethod
    def level(a: dict, margin: float, n_beyond: int) -> str:
        if margin is None or np.isnan(margin):
            return "unknown"
        if margin <= 0:
            return "red" if a.get("interlock") else "violated"
        if n_beyond and a.get("interlock"):
            return "red"
        yellow, red = Monitor.thresholds(a)
        red, yellow = red or 0, yellow or 0
        if margin < red:
            return "red"
        if margin < yellow:
            return "yellow"
        return "green"

    @staticmethod
    def thresholds(a: dict) -> tuple[float | None, float | None]:
        w = a.get("warn") or {}
        lim = a["limit"] if isinstance(a["limit"], (int, float)) else None
        yel = w.get("yellow", (w["yellow_pct"] / 100 * abs(lim)) if lim and "yellow_pct" in w else None)
        red = w.get("red", (w["red_pct"] / 100 * abs(lim)) if lim and "red_pct" in w else None)
        return yel, red

    @staticmethod
    def bar_scale(a: dict, yellow: float | None) -> float:
        """余量条满格对应的余量：有黄区时为黄区阈值的 2 倍，范围限值为半宽，其余为限值的一半。"""
        if yellow:
            return 2 * yellow
        lim = a["limit"]
        if isinstance(lim, (list, tuple)):
            return (lim[1] - lim[0]) / 2
        return abs(lim) / 2 or 1.0

    def _beyond(self, a: dict, vals: list[float]) -> int:
        op, lim = a["op"], a["limit"]
        if op == "le":
            return sum(1 for x in vals if x <= lim)
        if op == "ge":
            return sum(1 for x in vals if x >= lim)
        return 0

    # ---------------------------------------------------------------- update
    def update(self, t: float, values: dict[str, float], stage: str | None) -> list[dict]:
        rows = []
        win = int(self.cfg["eta_window_s"])
        for g in self.groups:
            c = self.o[g.cid]
            a = self.attrs[g.cid]
            vals = [values.get(k, np.nan) for k in g.keys]
            n_bad = sum(1 for x in vals if x is None or np.isnan(x))
            v = _vote(vals, a.get("vote"))
            g.hist.append(v)
            m = self.margin(a, v)
            nb = self._beyond(a, vals)
            # 联锁延时（如原料压力低低 7 s、锅炉给水 60 s）：表决值越限后计时
            key = (g.cid, g.scope)
            if a.get("delay_s") and m is not None and not np.isnan(m) and m <= 0:
                self._beyond_since.setdefault(key, t)
            else:
                self._beyond_since.pop(key, None)
            delay_el = round(t - self._beyond_since[key]) if key in self._beyond_since else None
            applies = [self.o[x].attrs["code"] for x in self.o.out(g.cid, "bound_to")]
            active = not applies or stage in applies
            eta = None
            if len(g.hist) > win and m is not None and m > 0:
                old = g.hist[-win - 1]
                rate = (v - old) / win                                # 每秒
                mrate = rate if a["op"] in ("le",) else -rate if a["op"] in ("ge", "le_ok") else None
                if mrate is not None and mrate < 0:
                    eta = m / -mrate
                    eta = round(eta) if eta <= self.cfg["eta_horizon_s"] else None
            cons = None
            if a.get("consequence_expr"):
                try:
                    cons = self.e._val(self.e.eval(a["consequence_expr"], g.binding))
                except (ExprError, KeyError):
                    cons = None
            ilk = self.o.out(g.cid, "implements")
            yel, red = self.thresholds(a)
            rows.append({
                "yellow": yel, "red": red, "bar_scale": self.bar_scale(a, yel), "input": a["input"],
                "unit": self.o[g.keys[0]].attrs.get("unit") if g.keys and g.keys[0] in self.o.objects else None,
                "id": g.cid, "name": c.name, "group": g.label, "scope": g.scope, "value": round(v, 4),
                "limit": a["limit"], "op": a["op"], "margin": None if m is None else round(m, 4),
                "level": self.level(a, m, nb) if active else "inactive", "n_beyond": nb, "n_inputs": len(g.keys),
                "eta_s": eta, "consequence": cons, "interlock": ilk[0] if ilk else None,
                "interlock_name": self.o[ilk[0]].name if ilk else None, "applies_to": applies,
                "kind": "interlock" if a.get("interlock") else "procedure",
                "delay_s": a.get("delay_s") or 0, "delay_elapsed": delay_el,
                "n_bad": n_bad, "degraded": 0 < n_bad < len(g.keys), "all_bad": n_bad == len(g.keys) and len(g.keys) > 0,
                "limit_note": f"{self.e.fid} 限值 {a['limit']}（其他炉 {a['limit_default']}），待核实" if "limit_default" in a else None,
            })
        return rows

    # -------------------------------------------------------------- predict
    def check_prediction(self, pred: Prediction, cur_rows: list[dict], stage: str | None,
                         header0: float) -> list[dict]:
        """预测越界（§7.4）：预测轨迹进入红区或触及联锁值，或超出（适用于当前步的）规程限值。
        预测量按 input 的角色名对应：h.cot_avg→cot、h.fg_p→fg_p、h.feed_p→feed_p；
        由同一共用系统供给的其他炉（for_each）按总管压力变化量平移。"""
        role_map = {"cot_avg": "cot", "fg_p": "fg_p", "feed_p": "feed_p"}
        out = []
        cur = {(r["id"], r["scope"]): r for r in cur_rows}
        for g in self.groups:
            c = self.o[g.cid]
            a = self.attrs[g.cid]
            role = a["input"].split(".")[-1]
            if role not in role_map:
                continue
            applies = [self.o[x].attrs["code"] for x in self.o.out(g.cid, "bound_to")]
            if applies and stage not in applies:
                continue
            if "h" in g.binding:
                hk = self.o[g.scope].attrs["hearth"]
                series = pred.hearths[hk][role_map[role]]
            elif "k" in g.binding and role == "feed_p":
                base = cur[(g.cid, g.scope)]["value"]
                series = [base + (x - header0) for x in pred.header]
            else:
                continue
            worst_t, worst_m, worst_v, lvl = None, None, None, None
            for t, v in enumerate(series):
                m = self.margin(a, v)
                if worst_m is None or m < worst_m:
                    worst_t, worst_m, worst_v = t, m, v
            lvl = self.level(a, worst_m, 0)
            if worst_t == 0:
                continue                 # 现在已经最差、建议不会让它更差：属于当前状态（约束面板显示），不算建议的预测越界
            if lvl in ("red", "violated"):
                bound = a["limit"]
                if a["op"] == "range":
                    bound = a["limit"][0] if worst_v < a["limit"][0] else a["limit"][1]
                out.append({"id": g.cid, "name": c.name, "group": g.label, "value": round(worst_v, 3),
                            "bound": bound, "margin": round(worst_m, 4), "t_s": worst_t, "level": lvl,
                            "kind": "cot_low" if role == "cot_avg" and worst_v < (bound if isinstance(bound, (int, float)) else 0)
                            else "cot_high" if role == "cot_avg" else "pressure",
                            "interlock": (self.o.out(g.cid, "implements") or [None])[0]})
        return out
