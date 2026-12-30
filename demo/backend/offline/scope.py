"""操作的作用范围与触发条件。

历史日志里的先后顺序只说明操作发生的位置，不能证明为什么操作。所以分两步：
1. 作用范围：按出现比例、每批次次数和发生位置，初判为单轮级 / 阶段级 / 事件级，专家可改。
2. 触发条件（事件级）：同一批次内比较“做了”与“没做”时的变量状态，各批次分别检验。
   找不到稳定条件的，只保留为历史操作事实（status=fact），不能确认、不进版本。
变量与各项界限都在 config/variables.yaml。
"""
from __future__ import annotations

import math
import sqlite3
from collections import Counter, defaultdict

import numpy as np
import pandas as pd
import yaml

from .. import paths
from ..engine.expr import Engine
from ..ontology.model import Ontology
from ..store.timeseries import read_wide
from . import data as D
from . import setup

ROUND, STAGE, EVENT = "单轮级", "阶段级", "事件级"
SCOPES = (ROUND, STAGE, EVENT)
PENDING = "待分析"
_file: dict = {}


def _path():
    p = paths.config_dir() / "variables.yaml"
    return p if p.exists() else paths.resource_dir() / "variables.yaml"


def base() -> dict:
    """配置文件里的内容，不含专家在“提取设置”里的改动。"""
    return D._load(_path())


def cfg() -> dict:
    """改完文件或“提取设置”，下次提取就生效，不用重启。"""
    p = _path()
    k = (str(p), p.stat().st_mtime_ns, setup.stamp())
    if _file.get("key") != k:
        c = setup.over_variables(base(), D.offline_config()["situation"]["quantities"])
        gs = {g["id"] for g in c["groups"]}
        for v, x in c["variables"].items():
            q = D.offline_config()["situation"]["quantities"].get(v) or {}
            if x.get("group") not in gs:
                raise ValueError(f"variables.yaml：{v} 的 group 不在 groups 里")
            if not (x.get("expr") or q.get("expr")):
                raise ValueError(f"variables.yaml：{v} 没有对应的判定量，需要写明 expr")
        _file.update(cfg=c, key=k)
    return _file["cfg"]


def variables() -> dict[str, dict]:
    qs, gs = D.offline_config()["situation"]["quantities"], {g["id"]: g for g in cfg()["groups"]}
    return {k: {**qs.get(k, {}), **v, "use": gs[v["group"]]["use"]} for k, v in cfg()["variables"].items()}


def say(sym: str) -> str:
    return {"SEC_OPEN": "投用二级喷枪", **D.offline_config()["extract"]["symbol_text"]}.get(sym, sym)


# ------------------------------------------------------------------ 专家改的作用范围
def overrides(con: sqlite3.Connection) -> dict[str, dict]:
    return {r["key"]: dict(r) for r in con.execute("SELECT * FROM op_scope")}


def set_override(con: sqlite3.Connection, key: str, scope: str | None, user: str) -> None:
    from datetime import datetime
    if scope and scope not in SCOPES:
        raise ValueError(f"作用范围只能是 {'、'.join(SCOPES)}")
    if scope == ROUND and not key.endswith(":loop"):
        raise ValueError("这项操作不在提量或升 COT 的轮次里，不能定为单轮级")
    con.execute("DELETE FROM op_scope WHERE key=?", (key,))
    if scope:
        con.execute("INSERT INTO op_scope (key, scope, user, ts) VALUES (?,?,?,?)", (key, scope, user, datetime.now().isoformat(timespec="seconds")))
    con.commit()


# ------------------------------------------------------------------ 单轮做法里保留哪些操作
def annotate(con: sqlite3.Connection, onto: Ontology, rounds: list[dict]) -> list[dict]:
    """给每一轮加上 core（主导动作）、practice（主导动作 + 单轮级的伴随动作）、others（同一轮里但不属于单轮做法的操作）。"""
    from .experience import _core
    ec, sc, ov = D.offline_config()["extract"], cfg()["scope"], overrides(con)
    ref = [r for r in rounds if r.get("usage") in ec["usage_for_experience"] and r["label"] not in ec["exclude_round_labels"]] or rounds
    lead = {b: _leading(onto, b) for b in {r["block"] for r in rounds}}
    n = Counter(r["block"] for r in ref)
    has = Counter((r["block"], s) for r in ref for s in set(r["skeleton"]))
    share: dict[str, float] = {}
    for s in {s for _, s in has}:
        bs = [b for b in n if has[b, s] / n[b] >= sc["seen_share"] and s not in lead[b]]
        share[s] = sum(has[b, s] for b in bs) / sum(n[b] for b in bs) if bs else 0.0
    off = cfg()["skip_ops"]                              # “提取设置”里不统计的操作
    keep = {s for s, v in share.items() if s not in off and (ov.get(f"{s}:loop") or {}).get("scope", ROUND if v >= sc["round_share"] else EVENT) == ROUND}
    for r in rounds:
        ld = lead[r["block"]]
        out = {s for s in r["skeleton"] if s not in ld and s not in keep and s in share}
        aux = [s for s in dict.fromkeys(r["skeleton"]) if s not in ld and s in keep]
        r["core"] = _core(r["skeleton"], out | set(aux))
        r["practice"] = [*r["core"], *aux]
        r["others"] = sorted(out)
    return rounds


def _leading_all(onto: Ontology) -> set[str]:
    return {s for o in onto.by_type("LoopBlock") for s in o.attrs.get("leading", [])}


def _leading(onto: Ontology, code: str) -> list[str]:
    ob = onto.get(f"SFC:{code}")
    return list(ob.attrs.get("leading", [])) if ob else []


# ------------------------------------------------------------------ 历史操作：每次发生的位置
def _group_ops(con, onto, bid: str, segs: list[dict], merge_s: float) -> list[dict]:
    """同一操作相隔很近的算一次；带上所属阶段、是否在轮内、距本阶段上一次主导动作多久。"""
    ec = D.offline_config()["extract"]
    ann = {r["op_log_id"]: r["label"] for r in con.execute("SELECT op_log_id, label FROM annotation WHERE op_log_id IS NOT NULL ORDER BY id")}
    T, off = pd.Timestamp, cfg()["skip_ops"]
    steps = [(s["code"], s["kind"], T(s["start_ts"]), T(s["end_ts"])) for s in segs if s["kind"] != "round" and s["end_ts"]]
    rnds = [(s["code"], T(s["start_ts"]), T(s["end_ts"])) for s in segs if s["kind"] == "round" and s["end_ts"]]
    out: list[dict] = []
    last: dict[str, dict] = {}
    main: dict[str, pd.Timestamp] = {}
    for o in con.execute("SELECT * FROM op_log WHERE batch_id=? AND symbol IS NOT NULL ORDER BY ts, id", (bid,)):
        if ann.get(o["id"]) in ec["exclude_log_labels"] or o["symbol"] in off and o["symbol"] not in _leading_all(onto):
            continue
        t, s = T(o["ts"]), o["symbol"]
        st = next((x for x in reversed(steps) if x[2] <= t <= x[3]), None)
        if st is None:
            continue
        g = last.get(s)
        if g is None or (t - g["last_ts"]).total_seconds() > merge_s:                  # 跨步序的连续操作仍算一次，归到开始的那一步
            rd = next((c for c, a, b in rnds if a <= t <= b), None)
            g = last[s] = {"batch": bid, "symbol": s, "stage": st[0], "loop": st[1] == "loop", "ts": t, "last_ts": t, "round": rd, "by": [],
                           "into_s": (t - st[2]).total_seconds(), "after_main_s": (t - main[st[0]]).total_seconds() if st[0] in main else None}
            out.append(g)
        g["last_ts"] = t
        if o["old_value"] is not None and o["new_value"] is not None:
            g["by"].append(float(o["new_value"] - o["old_value"]))
            g.setdefault("first_from", float(o["old_value"]))
            g["to"] = float(o["new_value"])
        if s in _leading(onto, st[0]):
            main[st[0]] = t
    return out


def _q(vals, nd=2) -> dict | None:
    from .evidence import stats
    s = stats(vals)
    return None if s is None else {k: round(v, nd) if isinstance(v, float) else v for k, v in s.items() if k != "unit"}


_cache: dict = {}


def analyse(con: sqlite3.Connection, onto: Ontology, rounds: list[dict], key=None) -> list[dict]:
    """参考批次里每种操作一行：出现比例、次数、位置、初判的作用范围；非单轮级的带上动作前后的变量状态。"""
    cfg()                                                # 先读配置，键里才是最新的
    k = (key, _file.get("key"), str(sorted((x["key"], x["scope"]) for x in overrides(con).values())))
    if key is not None and _cache.get("key") == k:
        return _cache["rows"]
    ec, sc, tc, ov = D.offline_config()["extract"], cfg()["scope"], cfg()["trigger"], overrides(con)
    refs = [r["batch_id"] for r in con.execute("SELECT batch_id, usage FROM batch_review ORDER BY batch_id") if r["usage"] in ec["usage_for_experience"]]
    segs = {b: D.segments(con, b) for b in refs}
    ops = [g for b in refs for g in _group_ops(con, onto, b, segs[b], sc["merge_s"])]
    use = [r for r in rounds if r["batch"] in set(refs) and r["label"] not in ec["exclude_round_labels"]]
    bad = {(r["batch"], r["round"]) for r in rounds if r["label"] in ec["exclude_round_labels"]}
    ops = [g for g in ops if (g["batch"], g["round"]) not in bad]
    by: dict[tuple, list[dict]] = defaultdict(list)
    for g in ops:
        by[(g["symbol"], "loop" if g["loop"] else g["stage"])].append(g)
    rows = []
    for (sym, where), gs in by.items():
        if where != "loop":
            rows.append(_step_row(sym, where, gs, refs, sc))
            continue
        n = Counter(r["block"] for r in use)
        has = Counter(r["block"] for r in use if sym in r["skeleton"])
        lead = [b for b in n if sym in _leading(onto, b)]
        for part in ([g for g in gs if g["stage"] in lead], [g for g in gs if g["stage"] not in lead]):
            if part:
                rows.append(_loop_row(sym, part, refs, n, has, sc, part[0]["stage"] in lead))
    for r in rows:
        o = None if r["leading"] else ov.get(r["key"])
        r["suggest"], r["scope"], r["scope_by"] = r["scope"], o["scope"] if o else r["scope"], o["user"] if o else None
    rows.sort(key=lambda r: (_order(onto, r["stages"][0]), SCOPES.index(r["scope"]), r["symbol"]))
    _states(con, onto, rows, use, refs, tc)
    for r in rows:
        if r["scope"] == EVENT and r["key"].endswith(":loop"):
            r["trigger"] = find_trigger(r["did"], r["not"], tc)
    if key is not None:
        _cache.update(key=k, rows=rows)
    return rows


def _order(onto: Ontology, code: str) -> int:
    seq = [o.attrs.get("code") or o.id.split(":")[1] for o in onto.by_type("Step", "LoopBlock")]
    return seq.index(code) if code in seq else len(seq)


def _base(sym, stages, gs, refs) -> dict:
    cnt = Counter(g["batch"] for g in gs)
    return {"symbol": sym, "name": say(sym), "stages": stages, "ops": gs, "times": len(gs), "batches": len(cnt), "of_batches": len(refs),
            "per_batch": _q([cnt.get(b, 0) for b in refs], 1), "leading": False}


def _step_row(sym, stage, gs, refs, sc) -> dict:
    r = _base(sym, [stage], gs, refs)
    ok = r["batches"] / max(1, len(refs)) >= sc["stage_share"]
    return {**r, "key": f"{sym}:{stage}", "share": None, "scope": STAGE, "near": False,
            "why": f"{r['batches']}/{len(refs)} 个批次在这一步都做过，不在提量轮次里" if ok else f"只有 {r['batches']}/{len(refs)} 个批次在这一步做过，暂定阶段级"}


def _loop_row(sym, gs, refs, n, has, sc, leading) -> dict:
    seen = [b for b in n if any(g["stage"] == b for g in gs)]
    main = [b for b in seen if has[b] / n[b] >= sc["seen_share"]] or seen
    v = sum(has[b] for b in main) / sum(n[b] for b in main)
    r = _base(sym, main, gs, refs)
    each = {b: [has[b], n[b]] for b in n if not leading or b in seen}
    scope = ROUND if leading or v >= sc["round_share"] else EVENT
    inside = sum(has[b] for b in main)
    return {**r, "key": f"{sym}:loop", "leading": leading, "share": round(v, 2), "each": each, "scope": scope,
            "near": not leading and abs(v - sc["round_share"]) < sc["near"],
            "why": "每轮的主导动作" if leading else "都发生在两轮之间，不属于任何一轮" if not inside else f"{inside}/{sum(n[b] for b in main)} 轮出现，" + (
                "基本每轮都做" if scope == ROUND else "不是每轮都做，每批次次数也不固定")}


# ------------------------------------------------------------------ 动作前后的变量状态
def _states(con, onto, rows, use, refs, tc) -> None:
    """一次取完：做之前、做之后；事件级再取“没做”的轮在同一时刻的状态。"""
    from . import situation as SI
    vs = {k: v for k, v in variables().items() if v["use"] in ("trigger", "round", "progress") and not v.get("values")}
    sig = {k: v for k, v in vs.items() if v["use"] != "progress"}
    first = {b: next((r for r in use if r["batch"] == b), None) for b in refs}
    pts: list[tuple] = []
    for r in rows:
        r["did"], r["not"], r["after"] = [], [], []
        if r["scope"] == ROUND:
            continue
        for g in r["ops"]:
            pts.append((g["batch"], g["ts"] - pd.Timedelta(seconds=tc["before_s"] - 1), g["stage"], g["round"], r["did"]))
            pts.append((g["batch"], g["last_ts"] + pd.Timedelta(seconds=tc["response_s"]), g["stage"], g["round"], r["after"]))
        if r["scope"] == EVENT and r["key"].endswith(":loop"):
            lag = [g["after_main_s"] for g in r["ops"] if g["after_main_s"] is not None]
            did = {(g["batch"], g["round"]) for g in r["ops"]}
            for x in use:                                    # 对照：没做的轮，取主导动作之后同样长的时刻
                t = [s for s, y in x["sym_t"] if y in _leading(onto, x["block"])]
                if lag and t and x["block"] in r["stages"] and (x["batch"], x["round"]) not in did:
                    pts.append((x["batch"], pd.Timestamp(x["start_ts"]) + pd.Timedelta(seconds=max(t) + float(np.median(lag))), x["block"], x["round"], r["not"]))
    eng = Engine(onto)
    pr = SI.Primer(eng, [("both(%s > 0)" if q.get("per") else "%s > 0") % q["expr"] for q in sig.values()])
    load: dict = {}
    for bid, t, stage, rd, dst in sorted(pts, key=lambda p: p[0]):
        if first[bid] is None:
            continue
        if bid not in load:
            load = {bid: _load(onto, bid)}
        i = load[bid].index.searchsorted(t) - 1
        p = {**first[bid], "block": stage, "no": int(rd.split("#")[1]) if rd else None, "start_ts": str(t), "load_start": round(float(load[bid].iloc[max(0, i)]), 1)}
        pr.at(p)
        c = SI.context(p)
        val = {k: [v for v in SI._values(eng, q, c) if isinstance(v, (int, float))] for k, q in sig.items()}
        dst.append({"batch": bid, "round": rd, "stage": stage, "ts": str(t), "load_pct": [p["load_start"]], "round_index": [p["no"]] if rd else [], **val})


def _load(onto, bid) -> pd.Series:
    res = D.Resolver(onto)
    cols = [k for ks in res.per_hearth("h.feed_pv").values() for k in ks]
    return read_wide(bid, cols)[cols].sum(axis=1) / res.eng.eval("furnace.design_feed") * 100


# ------------------------------------------------------------------ 触发条件
def _auc(did: list[float], no: list[float]) -> float:
    """随机取一次“做了”和一次“没做”，前者更低的概率。"""
    a, b = np.array(did)[:, None], np.array(no)[None, :]
    return float(((a < b) + 0.5 * (a == b)).mean())


def _cut(lo: list[float], hi: list[float]) -> tuple[float, float]:
    """把低的一侧和高的一侧分开的区间：错分最少的切点两边。"""
    xs = sorted(set(lo + hi))
    best = min(range(len(xs) - 1), key=lambda i: sum(x > xs[i] for x in lo) + sum(x <= xs[i] for x in hi), default=None)
    return (xs[best], xs[best + 1]) if best is not None else (xs[0], xs[0])


def _cluster(iv: dict[str, tuple[float, float]], tol: float, side: str) -> list[dict]:
    """各批次的界限区间能共用一个数的归为一组，用尽量少的数覆盖全部批次。界限取“做了”一侧的边缘：不把没做过的状态算进来。"""
    pad = {b: (lo - abs(lo) * tol, hi + abs(hi) * tol) for b, (lo, hi) in iv.items()}
    left, out = dict(pad), []
    while left:
        cut = min(hi for _, hi in left.values())
        grp = [b for b, (lo, hi) in left.items() if lo <= cut <= hi]
        x = max(iv[b][0] for b in grp) if side == "lt" else min(iv[b][1] for b in grp)
        unit = 10.0 ** (math.floor(math.log10(abs(x))) - 2) if x else 0.01                  # 三位有效数字，向“没做”一侧取整
        out.append({"value": float(f"{(math.ceil if side == 'lt' else math.floor)(round(x / unit, 6)) * unit:.4g}"), "batches": sorted(grp)})
        left = {b: v for b, v in left.items() if b not in grp}
    return sorted(out, key=lambda g: -len(g["batches"]))


def find_trigger(did: list[dict], no: list[dict], tc: dict) -> dict:
    """逐个变量、逐个批次比较。返回对比表，以及选出的条件（没有稳定条件时 found=None）。"""
    vs = {k: v for k, v in variables().items() if v["use"] in ("trigger", "round", "progress") and not v.get("values") and not v.get("off")}
    rows = []
    for k, v in vs.items():
        for side, agg in (("lt", min), ("gt", max)):
            g = {b: ([agg(x[k]) for x in did if x["batch"] == b and x[k]], [agg(x[k]) for x in no if x["batch"] == b and x[k]]) for b in {x["batch"] for x in did}}
            g = {b: x for b, x in g.items() if x[0] and x[1]}
            if not g:
                continue
            a = {b: _auc(*x) if side == "lt" else 1 - _auc(*x) for b, x in g.items()}
            w = {b: len(x[0]) * len(x[1]) for b, x in g.items()}
            rows.append({"var": k, "label": v.get("label", k), "unit": v.get("unit"), "use": v["use"], "side": side, "auc": round(sum(a[b] * w[b] for b in a) / sum(w.values()), 2),
                         "batches": len(a), "batches_ok": sum(x >= tc["auc_batch"] for x in a.values()),
                         "did": _q([x for d, _ in g.values() for x in d], 3), "not": _q([x for _, n in g.values() for x in n], 3), "_g": g})
    best = {}
    for r in rows:                                       # 每个变量留区分度高的方向
        if r["var"] not in best or r["auc"] > best[r["var"]]["auc"]:
            best[r["var"]] = r
    rows = sorted(best.values(), key=lambda r: -r["auc"])
    ok = [r for r in rows if r["use"] != "progress" and r["auc"] >= tc["auc_min"] and r["batches"] >= tc["min_batches"] and r["batches_ok"] / r["batches"] >= tc["batch_share"]]
    for r in rows:
        r["ok"] = r in ok
    pick = max(ok, key=lambda r: r["auc"] + (tc["prefer"] if r["use"] == "trigger" else 0), default=None)
    found = None
    if pick:
        iv = {b: _cut(*x) if pick["side"] == "lt" else _cut(x[1], x[0]) for b, x in pick["_g"].items()}
        groups = _cluster(iv, tc["tolerance"], pick["side"])
        found = {"var": pick["var"], "label": pick["label"], "unit": pick["unit"], "side": pick["side"], "auc": pick["auc"], "value": groups[0]["value"], "groups": groups}
    n = max((r["batches"] for r in rows), default=0)
    why = None if found else "历史上都做在两轮之间，找不到“没做”的情况来对照" if not no else (f"只有 {n} 个批次既有“做了”又有“没做”的情况，至少要 {tc['min_batches']} 个才能比较" if n < tc["min_batches"] else
                              "清单里的变量在“做了”和“没做”时没有稳定的差别")
    return {"found": found, "why": why, "compare": [{k: v for k, v in r.items() if k != "_g"} for r in rows], "n_did": len(did), "n_not": len(no)}
