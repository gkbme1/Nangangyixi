"""动态判断：逐秒跟踪一轮内各动作与 COT 的先后和时长，供动态判断型经验（StateJudgement）求值。

在线导航与离线回放用同一个 Tracker 和同一条表达式（now.*）。只产生提示，不产生动作。
"""
from __future__ import annotations

from collections import deque

from ..ontology.model import Obj, Ontology
from .advice import _cond, bound
from .expr import Engine

NAN = float("nan")
FUEL = ("FUEL_UP", "COT_UP")


class Tracker:
    """时间都折算成标准参数组的秒数（快速参数组把过程压缩了 scale 倍）。"""

    def __init__(self, scale: float = 1.0, low_step: float = 0.0):
        self.k, self.step = scale, low_step
        self.pre: dict[str, deque] = {}
        self.reset()

    def reset(self) -> None:
        """换步：上一轮与本阶段无关。"""
        self.code = self.first = self.last = self.last_code = None
        self.t0 = self.t_feed = self.t_fuel = self.t_end = None
        self.base: dict[str, float] = {}
        self.low: dict[str, tuple[float, float]] = {}
        self.drop, self.unsettled = 0.0, 0.0

    def tick(self, t: float, code: str | None, syms: list[str], cot: dict[str, float], held_s: float = 0.0,
             ended: float | None = None) -> dict:
        """code 本轮编号（不在轮内为 None）；syms 这一秒识别到的动作；held_s 稳态条件已连续成立的秒数；ended 上一轮的结束时刻。"""
        if code != self.code:
            if self.code is not None:                            # 上一轮结束（回稳）
                self.last, self.last_code, self.t_end = self.first, self.code, ended if ended is not None else t
            if code is not None:
                self.t0, self.first, self.t_feed, self.t_fuel = t, None, None, None
                self.base = {h: sum(q) / len(q) for h, q in self.pre.items() if q}
                self.low, self.drop, self.unsettled = {}, 0.0, 0.0
            self.code = code
        for h, v in cot.items():
            if v == v:
                self.pre.setdefault(h, deque(maxlen=max(1, round(5 * self.k)))).append(v)
        if code is not None:
            for s in syms:
                self.first = self.first or s
                if s == "FEED_UP" and self.t_feed is None:
                    self.t_feed = t
                if s in FUEL and self.t_fuel is None:
                    self.t_fuel = t
            for h, q in self.pre.items():
                m = sum(q) / len(q)
                if h not in self.low or m <= self.low[h][0] - max(self.step, 1e-9):
                    self.low[h] = (m, t)
                if h in self.base:
                    self.drop = max(self.drop, self.base[h] - m)
            self.unsettled = max(self.unsettled, t - self.t0 - held_s)
        return self.now(t)

    def now(self, t: float) -> dict:
        s = lambda x: NAN if x is None else (t - x) / self.k
        on = self.code is not None
        return {"first": self.first if on else None, "last": None if on else self.last,
                "round_s": s(self.t0) if on else NAN, "feed_s": s(self.t_feed) if on else NAN, "fuel_s": s(self.t_fuel) if on else NAN,
                "unsettled_s": self.unsettled / self.k if on else NAN, "drop": self.drop if on else NAN,
                "low_s": min((s(x[1]) for x in self.low.values()), default=NAN) if on else NAN,
                "wait_s": NAN if on else s(self.t_end)}


def hits(onto: Ontology, code: str, now: dict, eng: Engine) -> list[Obj]:
    """当前成立的已发布动态判断型经验。"""
    return [j for j in bound(onto, code, "StateJudgement", "published") if _cond(eng, j.attrs.get("trigger"), {"now": now})]


def value(j: Obj, now: dict, eng: Engine) -> float | None:
    try:
        v = float(eng.eval(j.attrs["value"], extra={"now": now}))
    except (KeyError, TypeError, ValueError):
        return None
    return None if v != v else round(v, 1)
