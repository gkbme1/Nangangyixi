"""Shared offline data access: effective segments (manual overrides auto),
signal series resolved through the ontology, per-round features (skeleton +
parameters + effect) used by the comparison page and experience extraction."""
from __future__ import annotations

import json
import sqlite3
from functools import lru_cache

import numpy as np
import pandas as pd
import yaml

from .. import paths
from ..engine.expr import Engine, Sig
from ..ontology.model import Ontology
from ..store.timeseries import read_wide

UI_CFG = paths.config_dir() / "ui.yaml"
OFFLINE_CFG = UI_CFG.parent / "offline.yaml"


def _load(path) -> dict:
    """升级安装保留现场的配置文件，其中没有的新配置项（顶层）取出厂默认。"""
    with open(paths.resource_dir() / path.name, encoding="utf-8") as f:
        base = yaml.safe_load(f)
    with open(path, encoding="utf-8") as f:
        return {**base, **yaml.safe_load(f)}


@lru_cache(maxsize=1)
def ui_config() -> dict:
    return _load(UI_CFG)


def base_config() -> dict:
    """配置文件里的内容，不含专家在“提炼设置”里的改动。"""
    c = _load(OFFLINE_CFG)
    with open(paths.resource_dir() / OFFLINE_CFG.name, encoding="utf-8") as f:      # 升级后新增的判定量也补进现场配置
        c["situation"]["quantities"] = {**yaml.safe_load(f)["situation"]["quantities"], **c["situation"]["quantities"]}
    return c


@lru_cache(maxsize=1)
def offline_config() -> dict:
    """正在生效的配置；保存“提炼设置”时重新读取。"""
    from . import setup
    return setup.over_offline(base_config())


# ------------------------------------------------------------------ segments
def segments(con: sqlite3.Connection, batch_id: str) -> list[dict]:
    """识别结果：同一 (kind, code) 有人工修正时用人工的。"""
    rows = [dict(r) for r in con.execute("SELECT * FROM segment WHERE batch_id=? ORDER BY start_ts, id", (batch_id,))]
    best: dict[tuple, dict] = {}
    for r in rows:
        k = (r["kind"], r["code"])
        if k not in best or r["auto_or_manual"] == "manual":
            best[k] = r
    out = sorted(best.values(), key=lambda r: (r["start_ts"], 0 if r["kind"] != "round" else 1))
    labels = {r["segment_id"]: r["label"] for r in con.execute(
        "SELECT segment_id, label FROM annotation WHERE segment_id IS NOT NULL ORDER BY id")}
    for r in out:
        r["label"] = labels.get(r["id"])
    return out


# ------------------------------------------------------------------- signals
class Resolver:
    """本体导航表达式（如 h.feed_pv、h.coils.coil_ds、furnace.o2）→ 位号列表（按炉膛分组）。"""

    def __init__(self, onto: Ontology):
        self.o = onto
        self.eng = Engine(onto)

    def keys(self, expr: str, hearth: str | None = None) -> list[str]:
        r = self.eng.eval(expr, {"h": hearth} if hearth else {})
        if not isinstance(r, Sig):
            raise ValueError(f"{expr} 不是信号")
        return r.keys

    def per_hearth(self, expr: str) -> dict[str, list[str]]:
        if expr.startswith("h."):
            return {self.o[h].attrs["hearth"]: self.keys(expr, h) for h in self.eng.hearths}
        return {"": self.keys(expr)}

    def derived_series(self, name: str, wide: pd.DataFrame, hearth: str) -> pd.Series:
        """少量常用派生量的向量化计算（用于画图，判据仍由引擎逐秒计算）。"""
        if name == "fg_p_vote":
            return wide[self.keys("h.fg_p", hearth)].median(axis=1)
        if name == "feed_p_vote":
            return wide[self.keys("h.feed_p", hearth)].median(axis=1)
        raise KeyError(name)


def series_for(res: Resolver, wide: pd.DataFrame, expr: str, agg: str = "mean") -> dict[str, pd.Series]:
    """返回 {炉膛: 序列}；派生量 h.<derived> 走向量化计算。"""
    out = {}
    tail = expr.split(".")[-1]
    if expr.startswith("h.") and tail in res.eng.derived:
        for h in res.eng.hearths:
            out[res.o[h].attrs["hearth"]] = res.derived_series(tail, wide, h)
        return out
    for h, keys in res.per_hearth(expr).items():
        cols = wide[keys]
        out[h] = cols.iloc[:, 0] if len(keys) == 1 else (cols.median(axis=1) if agg == "vote" else cols.mean(axis=1))
    return out


def constraint_margins(onto: Ontology, res: Resolver, wide: pd.DataFrame, ids: list[str]) -> list[dict]:
    """约束余量（% 限值）：表决值相对联锁值的距离，越小越危险。"""
    out = []
    for cid in ids:
        c = onto.get(cid)
        if c is None or not isinstance(c.attrs.get("limit"), (int, float)):
            continue
        lim, op = float(c.attrs["limit"]), c.attrs["op"]
        tags = onto.out(cid, "input")
        groups: dict[str, list[str]] = {}
        for t in tags:
            dev = onto.out(t, "measures")[0]
            label = onto[dev].attrs.get("hearth") or dev
            groups.setdefault(label, []).append(t)
        for label, g in groups.items():
            v = wide[[t for t in g if t in wide]].median(axis=1)
            m = (v - lim) / lim * 100 if op == "le" else (lim - v) / lim * 100
            out.append({"id": cid, "name": c.name, "group": label, "series": m.clip(upper=100)})   # ≥100% 视为充足
    return out


def constraint_limit(onto: Ontology, tags: set[str]) -> float:
    """以这些信号为输入的约束的限值（由本体 input 关系查出，不写约束编号）。"""
    for c in onto.by_type("Constraint"):
        if set(onto.out(c.id, "input")) & tags and isinstance(c.attrs.get("limit"), (int, float)):
            return float(c.attrs["limit"])
    return 0.0


# -------------------------------------------------------------------- rounds
def load_ops(con: sqlite3.Connection, batch_id: str) -> pd.DataFrame:
    ops = pd.read_sql("SELECT * FROM op_log WHERE batch_id=? ORDER BY ts, id", con, params=(batch_id,))
    ops["ts"] = pd.to_datetime(ops["ts"])
    return ops


def _hearth_of_loop(onto: Ontology, loop: str | None) -> str | None:
    if not loop or loop not in onto.objects:
        return None
    for d in onto.out(loop, "controls"):
        if onto[d].type == "Hearth":
            return onto[d].attrs["hearth"]
    return None


def _response(cot: dict, fg: dict, fp: dict, st: pd.Timestamp, en: pd.Timestamp, sym_t: list) -> dict:
    """一轮的开始状态与动态响应：COT 变化方向、幅度、开始变化的时刻，进料压力与燃料气压力的变化。
    开始状态取动作前 5 s 平均；压力变化取本轮内偏离开始值最大的一侧（带正负号）。"""
    c = offline_config()["evidence"]["response"]
    out: dict = {}
    pre = slice(st - pd.Timedelta(seconds=5), st - pd.Timedelta(seconds=1))
    s1 = pd.Timedelta(seconds=1)
    first = lambda *names: min((t for t, s in sym_t if s in names), default=None)
    if cot:
        base = {h: float(x.loc[pre].mean()) for h, x in cot.items()}
        sm = {h: x.loc[st - pd.Timedelta(seconds=4):en].rolling(5, min_periods=1).mean().loc[st:] - base[h] for h, x in cot.items()}
        long = {h: x.loc[st - pd.Timedelta(seconds=c["swing_pre_s"]):st - s1] for h, x in cot.items()}
        lead = min(sm, key=lambda h: float(sm[h].min()))                          # 跌得最深的炉膛
        moved = [(t - st).total_seconds() for x in sm.values() for t in x.index[(x.abs() >= c["cot_moved"]).to_numpy()][:1]]
        d0 = [x[x.abs() >= c["cot_moved"]].iloc[0] for x in sm.values() if (x.abs() >= c["cot_moved"]).any()]
        t_fuel = first("FUEL_UP", "COT_UP")
        step, low = offline_config()["dynamic"]["low_step"], 0.0        # 最后一次明显创新低的时刻，与在线跟踪同一算法
        for x in sm.values():
            m = float("inf")
            for t, v in x.items():
                if v <= m - step:
                    m, low = v, max(low, (t - st).total_seconds())
        out |= {"cot_start": round(min(base.values()), 1), "cot_swing_pre": round(max(float(x.max() - x.min()) for x in long.values()), 1),
                "cot_dir": None if not d0 else "下降" if sum(v < 0 for v in d0) * 2 > len(d0) else "上升",
                "cot_resp_s": min(moved) if moved else None, "cot_range": round(max(float(x.max() - x.min()) for x in sm.values()), 1),
                "cot_low_s": round((sm[lead].idxmin() - st).total_seconds()),
                "cot_turn_s": max(0, round(low - t_fuel)) if t_fuel is not None else None}
    for k, g, nd in (("fg_p", fg, 1), ("feed_p", fp, 3)):
        if not g:
            continue
        b = {h: float(x.loc[pre].mean()) for h, x in g.items()}
        dv = [float(v) for h, x in g.items() for v in (x.loc[st:en].min() - b[h], x.loc[st:en].max() - b[h])]
        out |= {f"{k}_start": round(min(b.values()), nd), f"{k}_delta": round(max(dv, key=abs), nd)}
    return out


def round_features(con: sqlite3.Connection, batch_id: str, onto: Ontology, wide: pd.DataFrame | None = None,
                   ts_dir=None) -> list[dict]:
    """每轮：动作骨架、参数（提量、燃料比例、跟进延时、等待）、效果（COT 最大跌幅、回稳时间、余量）。"""
    b = dict(con.execute("SELECT * FROM batch WHERE id=?", (batch_id,)).fetchone())
    segs = segments(con, batch_id)
    rounds = [s for s in segs if s["kind"] == "round" and s["end_ts"]]
    if not rounds:
        return []
    ops = load_ops(con, batch_id)
    ops["hearth"] = [_hearth_of_loop(onto, l) for l in ops["loop_ref"]]
    res = Resolver(onto)
    if wide is None:
        tags = sorted({k for e in ("h.cot_avg", "h.fg_p", "h.feed_p", "h.feed_pv") for ks in res.per_hearth(e).values() for k in ks})
        wide = read_wide(batch_id, tags, ts_dir=ts_dir)
    cot = series_for(res, wide, "h.cot_avg")
    feed_cols = [k for ks in res.per_hearth("h.feed_pv").values() for k in ks]
    load = wide[feed_cols].sum(axis=1) / res.eng.eval("furnace.design_feed") * 100 if set(feed_cols) <= set(wide) else None
    fg = series_for(res, wide, "h.fg_p_vote")
    fg_tags = {k for ks in res.per_hearth("h.fg_p").values() for k in ks}
    lim_fg = constraint_limit(onto, fg_tags)
    fp_keys = {k for ks in res.per_hearth("h.feed_p").values() for k in ks}
    fp = series_for(res, wide, "h.feed_p_vote") if fp_keys <= set(wide) else {}
    blocks = {s["code"]: s for s in segs if s["kind"] == "loop"}
    anns = {r["op_log_id"]: r["label"] for r in con.execute(
        "SELECT op_log_id, label FROM annotation WHERE op_log_id IS NOT NULL ORDER BY id")}
    rv = con.execute("SELECT usage, reason FROM batch_review WHERE batch_id=?", (batch_id,)).fetchone()
    conds = json.loads(b.get("cond_json") or "{}")
    out = []
    for i, r in enumerate(rounds):
        st, en = pd.Timestamp(r["start_ts"]), pd.Timestamp(r["end_ts"])
        o = ops[(ops["ts"] >= st) & (ops["ts"] <= en) & ops["symbol"].notna()]
        skip = set(offline_config()["extract"]["exclude_log_labels"])
        o = o[[anns.get(x) not in skip for x in o["id"]]]
        syms = []
        for s in o["symbol"]:
            if not syms or syms[-1] != s:
                syms.append(s)

        def net(sym_up, sym_down):
            vals = []
            for h, g in o.groupby("hearth"):
                g = g[g["symbol"].isin([sym_up, sym_down])]
                if len(g):
                    vals.append(float((g["new_value"] - g["old_value"]).sum()))
            return float(np.mean(vals)) if vals else 0.0

        feed = net("FEED_UP", "FEED_DOWN")
        feed_up = net("FEED_UP", "__")                    # 只计提量（返工减量不抵消）
        fuel = net("FUEL_UP", "FUEL_DOWN") + net("COT_UP", "__")
        t_feed = o.loc[o["symbol"] == "FEED_UP", "ts"].min()
        t_fuel = o.loc[o["symbol"].isin(["FUEL_UP", "COT_UP"]), "ts"].min()
        delay = (t_fuel - t_feed).total_seconds() if pd.notna(t_feed) and pd.notna(t_fuel) else None
        nxt = rounds[i + 1] if i + 1 < len(rounds) and rounds[i + 1]["parent"] == r["parent"] else None
        wait_end = pd.Timestamp(nxt["start_ts"]) if nxt else (
            pd.Timestamp(blocks[r["parent"]]["end_ts"]) if r["parent"] in blocks and blocks[r["parent"]]["end_ts"] else en)
        win = slice(st, en)
        sym_t = [((t - st).total_seconds(), x) for t, x in zip(o["ts"], o["symbol"])]
        drops = [float(cot[h].loc[st:st + pd.Timedelta(seconds=5)].mean() - cot[h].loc[win].min()) for h in cot]
        out.append({
            "batch": batch_id, "round": r["code"], "block": r["parent"], "no": int(r["code"].split("#")[1]),
            "segment_id": r["id"], "start_ts": str(st), "end_ts": str(en),
            "skeleton": syms, "skeleton_text": "→".join(syms),
            "feed_step": round(feed, 2), "feed_up": round(feed_up, 2), "fuel_delta": round(fuel, 2),
            "fuel_ratio": round(fuel / feed, 2) if feed > 0.1 else None,
            "fuel_delay_s": delay,
            "wait_min": round(max(0.0, (wait_end - en).total_seconds()) / 60, 2) if nxt else None,   # 块内最后一轮无“下一轮”
            "settle_min": round((en - st).total_seconds() / 60, 2),
            "cot_drop_max": round(max(drops), 1) if drops else None,
            "cot_min": round(float(min(cot[h].loc[win].min() for h in cot)), 1) if cot else None,
            "fg_margin_min": round(float(min(fg[h].loc[win].min() for h in fg)) - lim_fg, 1) if fg else None,
            "load_start": round(float(load.loc[:st].iloc[-1]), 1) if load is not None else None,
            "hv": b["hv"], "hv_value": b["hv"], "hv_level": b["hv_level"], "result": b["result"], "label": r.get("label"),
            "sym_t": sym_t, **_response(cot, fg, fp, st, en, sym_t),
            "n_ops": int(len(o)), "last_in_block": nxt is None,
            "usage": rv["usage"] if rv else None, "usage_reason": rv["reason"] if rv else None,   # 批次用途（专家确定）
            **{k: v for k, v in conds.items() if k not in ("hv", "hv_level")},              # 工况标签
        })
    return out


def jsonable(x):
    return json.loads(json.dumps(x, ensure_ascii=False, default=str))
