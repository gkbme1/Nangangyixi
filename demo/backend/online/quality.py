"""数据质量（概要设计 v0.3 表 3-6“数据坏值、断数”）。

只看 DCS 送来的数值本身：NaN 或超出仪表量程为坏值；有噪声的测量值在
`stale_s` 内一点不变为断数（数值冻结）。判定规则、量程与适用角色都在
config/online.yaml 的 `quality` 中。
"""
from __future__ import annotations

import numpy as np

from ..ontology.model import Ontology


class DataQuality:
    def __init__(self, onto: Ontology, tags: list[str], cfg: dict):
        self.cfg = cfg
        self.stale_s = float(cfg["stale_s"])
        self.skip_zero = bool(cfg.get("stale_skip_zero", True))
        stale_roles, ranges = set(cfg["stale_roles"]), cfg.get("ranges", {})
        self.tags = []
        for t in tags:
            role = onto[t].attrs.get("role") if t in onto.objects else None
            self.tags.append((t, role, role in stale_roles, ranges.get(role)))
        self.last: dict[str, tuple[float, float]] = {}       # 位号 → (数值, 开始不变的时刻)
        self.bad: dict[str, str] = {}

    def update(self, t: float, values: dict) -> dict[str, str]:
        bad = {}
        for tag, role, check_stale, rng in self.tags:
            x = values.get(tag)
            if x is None or (isinstance(x, float) and np.isnan(x)):
                bad[tag] = "坏值"
                self.last.pop(tag, None)
                continue
            if rng and not rng[0] <= x <= rng[1]:
                bad[tag] = "坏值（超量程）"
                continue
            if check_stale and not (self.skip_zero and x == 0):
                prev = self.last.get(tag)
                if prev is None or prev[0] != x:
                    self.last[tag] = (x, t)
                elif t - prev[1] >= self.stale_s:
                    bad[tag] = "断数"
        self.bad = bad
        return bad
