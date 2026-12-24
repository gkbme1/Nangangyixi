"""Batch usage: system pre-screen + expert decision (概要设计 v0.3 §3.2.3).

Only *reference* batches feed experience statistics; only *abnormal* batches
with a verified reason feed risk patterns. The pre-screen is advice: it looks
at the outcome (time vs. same-condition group, COT, trip / rework) and at the
process (rework, frequent adjustment, slow response) and suggests a usage;
the expert decides, with name, time and reason recorded on the batch.
"""
from __future__ import annotations

import json
import sqlite3
from collections import defaultdict
from datetime import datetime

import numpy as np
import pandas as pd

from . import data as D

USAGES = ("reference", "abnormal", "excluded", "pending")


def cfg() -> dict:
    return D.offline_config()["review"]


def conditions(b: dict) -> dict:
    """批次工况：标签（原料、投料类型、另一台炉）+ 热值等级。"""
    c = json.loads(b.get("cond_json") or "{}")
    c["hv_level"] = b.get("hv_level")
    return c


def _group_key(b: dict) -> tuple:
    c = conditions(b)
    return tuple(c.get(k) for k in cfg()["group_by"])


def prescreen_all(con: sqlite3.Connection) -> dict[str, dict]:
    c = cfg()
    batches = [dict(r) for r in con.execute("SELECT * FROM batch ORDER BY start_ts")]
    tot = {}
    for b in batches:
        st = json.loads(b["stats_json"] or "{}")
        tot[b["id"]] = st.get("recognized", {}).get("total_min", st.get("total_min"))
    groups: dict[tuple, list[float]] = defaultdict(list)
    for b in batches:
        if b["result"] == "normal" and tot[b["id"]]:
            groups[_group_key(b)].append(tot[b["id"]])
    all_normal = [v for vs in groups.values() for v in vs]
    out = {}
    for b in batches:
        st = json.loads(b["stats_json"] or "{}")
        segs = D.segments(con, b["id"])
        rounds = [s for s in segs if s["kind"] == "round" and s["end_ts"]]
        ops = D.load_ops(con, b["id"])
        sym = ops[ops["symbol"].notna()]
        outcome, process = [], []
        g = groups.get(_group_key(b), [])
        ref = g if len(g) >= 3 else all_normal
        med = float(np.median(ref)) if ref else None
        t = tot[b["id"]]
        if t and med and t > med * c["time_ratio_flag"]:
            outcome.append(f"总用时 {t:.0f} min，为{'同工况组' if ref is g else '全部正常批次'}中位数 {med:.0f} min 的 {t / med:.1f} 倍")
        if st.get("cot_min") is not None and st["cot_min"] < c["cot_low_flag"]:
            outcome.append(f"COT 最低 {st['cot_min']} ℃（低于 {c['cot_low_flag']} ℃）")
        if b["result"] == "trip":
            outcome.append(f"联锁停车：{b['trip_cause']}")
        downs = sym[sym["symbol"] == "FEED_DOWN"]
        first_down = None
        if len(downs):
            t0 = downs["ts"].iloc[0]
            first_down = next((r["code"] for r in rounds if pd.Timestamp(r["start_ts"]) <= t0 <= pd.Timestamp(r["end_ts"])), None)
            process.append(f"有返工减量 {len(downs)} 次" + (f"（{first_down}）" if first_down else ""))
        if rounds:
            dur = [(pd.Timestamp(r["end_ts"]) - pd.Timestamp(r["start_ts"])).total_seconds() / 60 for r in rounds]
            if float(np.median(dur)) > c["round_median_min_flag"]:
                process.append(f"每轮回稳中位 {np.median(dur):.1f} min，调整后响应偏慢")
            if len(sym) / len(rounds) > c["ops_per_round_flag"]:
                process.append(f"每轮平均 {len(sym) / len(rounds):.1f} 条操作，调整频繁")
        if b["result"] == "trip":
            suggest, reason = "abnormal", f"投料中触发“{b['trip_cause']}”停车" + (f"，停车前一轮 {rounds[-1]['code']}" if rounds else "")
        elif b["result"] != "normal":
            suggest = "abnormal"
            reason = "；".join(x for x in [f"{first_down} 调整过量后返工" if first_down else "", *outcome] if x) or "投料结果异常"
        elif outcome or process:
            suggest, reason = "pending", ""
        else:
            suggest, reason = "reference", ""
        issue = first_down or (rounds[-1]["code"] if rounds and b["result"] == "trip" else None)
        out[b["id"]] = {"suggest": suggest, "reason": reason, "issue_round": issue, "outcome": outcome, "process": process,
                        "group": dict(zip(c["group_by"], _group_key(b))), "group_median_min": med}
    return out


def reviews(con: sqlite3.Connection) -> dict[str, dict]:
    return {r["batch_id"]: {**dict(r), "prescreen": json.loads(r["prescreen_json"] or "null")}
            for r in con.execute("SELECT * FROM batch_review")}


def usage_of(con: sqlite3.Connection) -> dict[str, str]:
    return {r["batch_id"]: r["usage"] for r in con.execute("SELECT batch_id, usage FROM batch_review")}


def set_review(con: sqlite3.Connection, bid: str, usage: str, reason: str = "", reviewer: str | None = None,
               prescreen: dict | None = None) -> dict:
    if usage not in USAGES:
        raise ValueError(f"用途只能是 {list(USAGES)}")
    if not con.execute("SELECT 1 FROM batch WHERE id=?", (bid,)).fetchone():
        raise KeyError(bid)
    reason = (reason or "").strip()
    if usage in ("abnormal", "excluded") and not reason:
        raise ValueError("异常批次 / 排除需要写明经核实的原因")
    pre = prescreen if prescreen is not None else prescreen_all(con).get(bid)
    row = {"batch_id": bid, "usage": usage, "reason": reason, "reviewer": reviewer or cfg()["default_reviewer"],
           "ts": datetime.now().isoformat(timespec="seconds"), "prescreen_json": json.dumps(pre, ensure_ascii=False)}
    con.execute("INSERT OR REPLACE INTO batch_review (batch_id, usage, reason, reviewer, ts, prescreen_json) "
                "VALUES (:batch_id, :usage, :reason, :reviewer, :ts, :prescreen_json)", row)
    con.commit()
    return row


def accept_prescreen(con: sqlite3.Connection, reviewer: str | None = None, only_unreviewed: bool = True) -> dict:
    """按初筛意见批量确定（专家一次确认多条）：参考 / 异常（初筛理由作为核实原因）；待确定的不动。"""
    pre = prescreen_all(con)
    done = usage_of(con)
    n = defaultdict(int)
    for bid, p in pre.items():
        if only_unreviewed and bid in done:
            continue
        if p["suggest"] in ("reference", "abnormal"):
            set_review(con, bid, p["suggest"], p["reason"], reviewer, p)
            n[p["suggest"]] += 1
    return dict(n)
