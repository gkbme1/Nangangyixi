"""参数组（标准 / 快速，概要设计 v0.3 §2.1）。

快速参数组把模拟装置的动态和导航中的时间类参数按同一比例 time_scale 压缩。
哪些参数按什么方式换算写在 config/profiles.yaml，代码只做通用的路径换算。
"""
from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path

import yaml

CONFIG = Path(__file__).resolve().parents[1] / "config" / "profiles.yaml"


def load_profiles(path: str | Path | None = None) -> dict:
    with open(path or CONFIG, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _apply(node, parts: list[str], fn) -> None:
    if not parts or not isinstance(node, dict):
        return
    head, rest = parts[0], parts[1:]
    keys = list(node) if head == "*" else ([head] if head in node else [])
    for k in keys:
        if rest:
            _apply(node[k], rest, fn)
        elif node[k] is not None:
            v = node[k]
            node[k] = [fn(x) for x in v] if isinstance(v, list) else fn(v)


def scale_tree(cfg: dict, rules: dict, k: float) -> dict:
    """按 rules（time / rate / per_rate / minutes → 路径列表）换算 cfg 的副本。"""
    out = copy.deepcopy(cfg)
    if k == 1.0:
        return out
    fns = {"time": lambda x: x * k, "minutes": lambda x: x * k, "per_rate": lambda x: x * k, "rate": lambda x: x / k}
    for kind, paths in (rules or {}).items():
        for p in paths:
            _apply(out, p.split("."), fns[kind])
    return out


@dataclass
class Profile:
    name: str
    time_scale: float
    text: str
    rules: dict = field(default_factory=dict)
    min_window_s: int = 5

    @classmethod
    def get(cls, name: str | None = None) -> "Profile":
        c = load_profiles()
        name = name or c["default"]
        if name not in c["sets"]:
            raise KeyError(f"未知参数组 {name}（可选：{'、'.join(c['sets'])}）")
        s = c["sets"][name]
        return cls(name, float(s["time_scale"]), s.get("text", ""), c.get("scale", {}), int(c.get("min_window_s", 5)))

    def window(self, s: float) -> int:
        """slope / std 时间窗（采样点数）：× time_scale，至少 min_window_s，且不长于原窗口。"""
        if self.time_scale == 1.0:
            return int(s)
        return int(min(s, max(round(s * self.time_scale), self.min_window_s)))

    @property
    def fast(self) -> bool:
        return self.time_scale != 1.0

    def scale(self, part: str, cfg: dict) -> dict:
        return scale_tree(cfg, self.rules.get(part, {}), self.time_scale)

    def scale_params(self, params: dict) -> dict:
        """经验 / 规则参数里的时间类参数换算（幅度类不变）。"""
        return self.scale("advice", params)

    def info(self) -> dict:
        return {"name": self.name, "time_scale": self.time_scale, "text": self.text}


def listing() -> list[dict]:
    c = load_profiles()
    return [{"name": k, "time_scale": v["time_scale"], "text": v.get("text", ""), "default": k == c["default"]}
            for k, v in c["sets"].items()]
