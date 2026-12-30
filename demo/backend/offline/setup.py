"""提炼设置：提取前先确定看哪些变量、看什么变化、统计哪些操作。

默认值在 config/offline.yaml 和 config/variables.yaml；专家在经验库“提炼设置”里改过的存成 extract.local.yaml，盖在默认值上。
只影响下一次提取和分析；已确认、已发布的经验不变。只能在系统算得出来的变量里选，不能在这里新增位号。
  layer   适用工况：参数按哪些工况分开统计
  differ  适用工况：做法不同时对比哪些变量
  event   事件级操作：观察哪些变量的哪种变化（判定量代码；o2 看数值，o2_swing 看波动，o2_slope 看突变）
  ops_off 不统计的操作
  swing_s 波动看最近多少秒
"""
from __future__ import annotations

import os
import sqlite3
import threading
from collections import Counter
from datetime import datetime
from functools import wraps
from pathlib import Path

import yaml

from .. import paths
from ..ontology.model import Ontology

WAIT_S = 60                                              # 保存时最多等正在进行的统计多久
_busy, _n = threading.Condition(), [0]
LISTS = ("layer", "differ", "event", "ops_off")


# ------------------------------------------------------------------ 存取
def file() -> Path:
    """开发方式放数据目录：仓库的 config/ 会被提交和打进安装包。"""
    return (paths.config_dir() if paths.home() else paths.data_dir()) / "extract.local.yaml"


def stamp():
    """设置改过没有，用在各处缓存的键里。"""
    try:
        s = file().stat()
        return s.st_mtime_ns, s.st_size
    except OSError:
        return None


def read() -> dict:
    """保存过的设置。没有或读不出来时返回空，全部用默认。"""
    try:
        d = yaml.safe_load(file().read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    if not isinstance(d, dict):
        return {}
    out = {k: d[k] for k in LISTS if isinstance(d.get(k), list) and all(isinstance(x, str) for x in d[k])}
    if isinstance(d.get("swing_s"), (int, float)) and not isinstance(d["swing_s"], bool):
        out["swing_s"] = d["swing_s"]
    return out | {k: str(d[k]) for k in ("by", "at") if d.get(k)}


def steady(fn):
    """统计从头到尾用同一份设置：做完之前，保存设置的请求先等着。"""
    @wraps(fn)
    def run(*a, **k):
        with _busy:
            _n[0] += 1
        try:
            return fn(*a, **k)
        finally:
            with _busy:
                _n[0] -= 1
                _busy.notify_all()
    return run


def _write(d: dict | None) -> None:
    with _busy:                                          # 持有期间新的统计也不会开始
        if not _busy.wait_for(lambda: _n[0] == 0, WAIT_S):
            raise ValueError("系统正在统计或验证，设置没有保存，请稍后再试")
        _replace(d)


def _replace(d: dict | None) -> None:
    from . import data as D
    p = file()
    if d is None:
        p.unlink(missing_ok=True)
    else:
        p.parent.mkdir(parents=True, exist_ok=True)
        tmp = p.with_suffix(".tmp")
        tmp.write_text(yaml.safe_dump(d, allow_unicode=True, sort_keys=False), encoding="utf-8")
        os.replace(tmp, p)
    D.offline_config.cache_clear()


# ------------------------------------------------------------------ 盖在默认配置上
def derive(c: dict) -> None:
    """给每个连续变化的量配上“波动”和“突变”两种判定量；配置里已经写了的不动。"""
    qs = c["situation"]["quantities"]
    for k, q in list(qs.items()):
        if q["group"] not in ("炉膛", "全炉") or q.get("values") or q.get("risk") or "(" in q["expr"]:
            continue
        for f, x in c["changes"].items():
            if x.get("func") and f"{k}_{f}" not in qs:
                u = q.get("unit") or ""
                qs[f"{k}_{f}"] = {"group": "波动与突变", "label": q["label"] + x["suffix"], "expr": f"{x['func']}({q['expr']}, {x['window_s']:g})",
                                  "unit": f"{u}{x.get('per', '')}" or None, "base": k, "note": x["how"], **({"per": q["per"]} if q.get("per") else {})}


def over_offline(c: dict) -> dict:
    from .situation import _SWING
    derive(c)
    s = read()
    if "layer" in s:
        c["extract"]["layer_by"] = [k for k in c["extract"]["scope_keys"] if k in s["layer"]]
    if "swing_s" in s:
        for q in c["situation"]["quantities"].values():
            if m := _SWING.match(q["expr"]):
                q["expr"] = f"swing({m[1]}, {s['swing_s']:g})"
    return c


def over_variables(c: dict, qs: dict) -> dict:
    """c 是 variables.yaml 的内容。没选的变量只是不再拿来找触发条件（off），操作后的响应照常统计。"""
    s, use = read(), {g["id"]: g["use"] for g in c["groups"]}
    c["skip_ops"] = set(s.get("ops_off", []))
    if "differ" in s:
        c["differ"]["vars"] = [v for v in s["differ"] if v in qs] or c["differ"]["vars"]
    if "event" in s:
        vs, new = c["variables"], next(g["id"] for g in c["groups"] if g["use"] == "trigger")
        for v, x in vs.items():
            if use[x["group"]] in ("round", "trigger") and v not in s["event"]:
                x["off"] = True
        for v in s["event"]:
            if v in qs and v not in vs:
                vs[v] = {"group": (vs.get(qs[v].get("base")) or {}).get("group", new)}
    return c


# ------------------------------------------------------------------ 页面：可选项、当前选择、默认值
def _forms(off: dict) -> list[dict]:
    return [{"id": k, "name": x["name"], "how": x["how"], "window_s": x.get("window_s")} for k, x in off["changes"].items()]


def _rows(off: dict, var: dict) -> list[dict]:
    """每个变量一行，cells：{变化场景: 判定量代码}。"""
    qs, rows = off["situation"]["quantities"], []
    forms = [k for k, x in off["changes"].items() if x.get("func")]
    for k, q in qs.items():
        if q["group"] in ("炉膛", "全炉") and "(" not in q["expr"]:
            rows.append({"id": k, "label": q["label"], "unit": q.get("unit"), "cells": {"level": k} | {f: f"{k}_{f}" for f in forms if f"{k}_{f}" in qs}})
    use, seen = {g["id"]: g["use"] for g in var["groups"]}, {c for r in rows for c in r["cells"].values()}
    return rows + [{"id": k, "label": x.get("label", k), "unit": x.get("unit"), "cells": {"level": k}} for k, x in var["variables"].items()     # 配置里另写表达式的
                   if use[x["group"]] in ("round", "trigger") and k not in seen]


def options() -> dict:
    """可选的变量与默认选择，都从配置得出。"""
    from . import data as D
    from . import scope as SC
    off, var = D.base_config(), SC.base()
    derive(off)
    qs, ec = off["situation"]["quantities"], off["extract"]
    rows = _rows(off, var)
    acted = set(var.get("acted", []))
    cats = [{"id": k, "label": qs[k]["label"], "layer": k, "cells": {"level": "hv_value" if k == "hv_level" else k}} for k in ec["scope_keys"]]
    use = {g["id"]: g["use"] for g in var["groups"]}
    pos = [k for k, x in var["variables"].items() if use[x["group"]] == "progress"]
    guard = [k for k, x in var["variables"].items() if use[x["group"]] == "guard"]
    name = lambda k: var["variables"][k].get("label") or qs[k]["label"]
    return {"forms": _forms(off), "cats": cats, "signals": [r for r in rows if r["id"] not in acted], "acted": [r["label"] for r in rows if r["id"] in acted], "watch": rows,
            "position": [name(k) for k in pos], "guard": [name(k) for k in guard], "unrecorded": var.get("unrecorded", []),
            "layer_min_batches": ec.get("layer_min_batches", 0), "swing_range": off["situation"].get("window_s") or [60, 1800],
            "defaults": {"layer": [k for k in ec["scope_keys"] if k in ec.get("layer_by", [])], "differ": var["differ"]["vars"],
                         "event": [k for k, x in var["variables"].items() if use[x["group"]] in ("round", "trigger")], "ops_off": [],
                         "swing_s": off["changes"]["swing"]["window_s"]}}


def _locked(onto: Ontology) -> set[str]:
    """每轮的主导动作：轮就是按它们划分的，不能去掉。"""
    from . import scope as SC
    return SC._leading_all(onto)


def operations(con: sqlite3.Connection, onto: Ontology) -> dict:
    """本体里定义的操作，以及日志里有、但还没有对应操作的记录。"""
    from . import scope as SC
    say = _kinds()
    n = {r[0]: (r[1], r[2]) for r in con.execute("SELECT symbol, COUNT(*), COUNT(DISTINCT batch_id) FROM op_log WHERE symbol IS NOT NULL AND batch_id IS NOT NULL GROUP BY symbol")}
    lock, rows = _locked(onto), []
    for s in onto.meta.get("symbols", []):
        if s["symbol"] not in {r["id"] for r in rows}:
            c = n.get(s["symbol"], (0, 0))
            rows.append({"id": s["symbol"], "label": SC.say(s["symbol"]), "loop": say.get(s["loop_kind"], s["loop_kind"]), "times": c[0], "batches": c[1], "locked": s["symbol"] in lock})
    other: Counter = Counter()
    for tag, c in con.execute("SELECT tag, COUNT(*) FROM op_log WHERE symbol IS NULL AND batch_id IS NOT NULL GROUP BY tag"):
        o = onto.get(tag) or onto.get(str(tag).split(".")[0])
        other[o.name if o else str(tag)] += c
    return {"ops": rows, "other": {"times": sum(other.values()), "names": [k for k, _ in other.most_common(6)], "kinds": len(other)}}


def _kinds() -> dict:
    from . import data as D
    return D.ui_config().get("loop_kind_names", {})


def view(con: sqlite3.Connection, onto: Ontology) -> dict:
    s, o = read(), options()
    d = o["defaults"]
    return {**o, **operations(con, onto), "value": {k: s.get(k, d[k]) for k in d}, "changed": bool(s), "by": s.get("by"), "at": s.get("at")}


# ------------------------------------------------------------------ 保存
def save(d: dict, onto: Ontology, user: str) -> None:
    """只收认识的选项；与默认完全相同就不留文件，以后默认值更新时跟着更新。"""
    o = options()
    ok = {"layer": {c["layer"] for c in o["cats"]}, "event": {v for r in o["watch"] for v in r["cells"].values()},
          "differ": {v for r in o["cats"] + o["signals"] for v in r["cells"].values()} | set(o["defaults"]["differ"]),
          "ops_off": {s["symbol"] for s in onto.meta.get("symbols", [])}}
    out = {}
    for k in LISTS:
        bad = [x for x in d[k] if x not in ok[k]]
        if bad:
            raise ValueError(f"没有这个选项：{'、'.join(bad)}")
        out[k] = [x for x in dict.fromkeys(d[k])]
    if not out["differ"]:
        raise ValueError("“做法不同时对比”至少选一个变量")
    if not out["event"]:
        raise ValueError("事件级操作至少要观察一个变量，否则找不到触发条件")
    if lock := set(out["ops_off"]) & _locked(onto):
        from . import scope as SC
        raise ValueError(f"{'、'.join(sorted(map(SC.say, lock)))}是每轮的主导动作，不能去掉")
    lo, hi = o["swing_range"]
    if not lo <= d["swing_s"] <= hi:
        raise ValueError(f"波动的统计时长应在 {lo / 60:g}～{hi / 60:g} 分钟之间")
    out["swing_s"] = d["swing_s"]
    norm = lambda x: {k: sorted(v) if isinstance(v, list) else v for k, v in x.items()}
    _write(None if norm(out) == norm(o["defaults"]) else {**out, "by": user, "at": datetime.now().isoformat(timespec="minutes")})


def reset() -> None:
    _write(None)
