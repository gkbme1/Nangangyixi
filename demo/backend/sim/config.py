"""Load sim.yaml and expand tag templates into concrete DCS tags.

The simulator code only refers to *roles* (feed_sp, cot_avg, ...); every tag
name comes from the YAML templates, so no tag is hard-coded in Python.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

CONFIG_DIR = Path(__file__).resolve().parents[2] / "config"


def _fmt(tpl: Any, **kw) -> Any:
    if isinstance(tpl, list):
        return [_fmt(t, **kw) for t in tpl]
    return tpl.format(**kw)


@dataclass
class TagMap:
    """role -> tag (or list of tags for redundant transmitters / multi-tag roles)."""

    furnace: dict[str, Any] = field(default_factory=dict)
    hearth: dict[str, dict[str, Any]] = field(default_factory=dict)   # h -> role -> tag
    coil: dict[int, dict[str, str]] = field(default_factory=dict)     # c -> role -> tag
    shared: dict[str, str] = field(default_factory=dict)
    affected: dict[str, Any] = field(default_factory=dict)
    # reverse index tag -> (scope, key, role)
    index: dict[str, tuple[str, Any, str]] = field(default_factory=dict)

    def all_tags(self) -> list[str]:
        return list(self.index.keys())


def build_tagmap(cfg: dict) -> TagMap:
    pfx = cfg["pfx"]
    t = cfg["tags"]
    tm = TagMap()

    def reg(scope, key, role, value):
        for tag in value if isinstance(value, list) else [value]:
            tm.index[tag] = (scope, key, role)

    for role, tpl in t["furnace"].items():
        tm.furnace[role] = _fmt(tpl, pfx=pfx)
        reg("furnace", None, role, tm.furnace[role])
    for h in cfg["hearths"]:
        d = {role: _fmt(tpl, pfx=pfx, h=h) for role, tpl in t["hearth"].items()}
        d.update({role: _fmt(tpl, pfx=pfx, h=h) for role, tpl in t["hearth_specific"][h].items()})
        tm.hearth[h] = d
        for role, v in d.items():
            reg("hearth", h, role, v)
        for c in cfg["coils"][h]:
            cd = {role: _fmt(tpl, pfx=pfx, c=c) for role, tpl in t["coil"].items()}
            tm.coil[c] = cd
            for role, v in cd.items():
                reg("coil", c, role, v)
    for role, tpl in t["shared"].items():
        tm.shared[role] = _fmt(tpl, pfx=pfx)
        reg("shared", None, role, tm.shared[role])
    for role, tpl in t["affected"].items():
        tm.affected[role] = _fmt(tpl, pfx=pfx, opfx=cfg.get("other_pfx", ""))
        reg("affected", None, role, tm.affected[role])
    return tm


def load_sim_config(path: str | Path | None = None, overrides: dict | None = None) -> dict:
    path = Path(path) if path else CONFIG_DIR / "sim.yaml"
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    if overrides:
        _deep_update(cfg, overrides)
    # 按炉号覆盖联锁限值（如 F-002 的底部燃料气压力低低限值与 F-001 不同）
    ov = (cfg.get("pfx_overrides") or {}).get(str(cfg["pfx"]), {})
    for ilk in cfg["interlocks"]:
        ilk.update(ov.get("interlocks", {}).get(ilk["id"], {}))
    return cfg


def _deep_update(base: dict, upd: dict) -> None:
    for k, v in upd.items():
        if isinstance(v, dict) and isinstance(base.get(k), dict):
            _deep_update(base[k], v)
        else:
            base[k] = v
