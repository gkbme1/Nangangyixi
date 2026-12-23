"""Offline batch recognition (开发说明 §8.1): replay a batch second by second
through the same Engine + SFCRunner used online, cut step / loop / round
segments by the §7.2 rules, and compare with the script's ground truth.

    python -m backend.offline.recognize              # 全部批次：识别、写库、对照真值
    python -m backend.offline.recognize --batch B-2025-11
"""
from __future__ import annotations

import argparse
from pathlib import Path
import json
import multiprocessing
import os
import sqlite3
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from datetime import datetime, timedelta

import numpy as np
import pandas as pd

from ..engine.expr import Engine
from ..engine.sfc import SFCRunner
from ..ontology import versions as V
from ..ontology.model import Ontology
from ..procs import pool_worker_init
from ..store import db as store
from ..store.timeseries import read_wide


def furnace_tags(onto: Ontology, fid: str) -> set[str]:
    devs = {fid, *onto.hearths(fid)} | {c for h in onto.hearths(fid) for c in onto.coils(h)}
    return {s.id for s in onto.by_type("Signal") if set(onto.out(s.id, "measures")) & devs}


def field_confirmations(onto: Ontology, fid: str, logs: pd.DataFrame) -> list[tuple[str, datetime]]:
    """离线：外操确认来自历史现场日志——全部燃烧器点燃即视为确认（§4.4、本体 confirm.offline_evidence）。"""
    out = []
    n_burners = sum(len(onto.out(h, "contains", "Burner")) for h in onto.hearths(fid))
    for st in onto.by_type("Step"):
        c = st.attrs.get("confirm")
        if not c or c.get("offline_evidence") != "field_logs_all_burners":
            continue
        f = logs[(logs["source"] == "现场") & (logs["action"] == "OPEN")].sort_values("ts")
        if len(f) >= n_burners:
            out.append((c["id"], f["ts"].iloc[n_burners - 1]))
    return out


def recognize_batch(con: sqlite3.Connection, batch_id: str, onto: Ontology, ts_dir=None) -> dict:
    b = dict(con.execute("SELECT * FROM batch WHERE id=?", (batch_id,)).fetchone())
    eng = Engine(onto)
    fid = eng.fid
    wide = read_wide(batch_id, ts_dir=ts_dir)
    t0 = wide.index[0]
    tags = eng.needed_tags
    missing = [t for t in tags if t not in wide.columns]
    if missing:
        raise KeyError(f"时序缺少位号 {missing}")
    cols = {t: wide[t].to_numpy(dtype=float) for t in tags}
    logs = pd.read_sql("SELECT * FROM op_log WHERE batch_id=? ORDER BY ts, id", con, params=(batch_id,))
    logs["ts"] = pd.to_datetime(logs["ts"])
    sec = lambda ts: int(round((ts - t0).total_seconds()))
    by_sec: dict[int, list] = defaultdict(list)
    for r in logs.itertuples():
        by_sec[sec(r.ts)].append(r)
    ftags = furnace_tags(onto, fid)
    first = logs[logs["tag"].isin(ftags)]
    start_s = sec(first["ts"].iloc[0]) if len(first) else 0
    confirms = {sec(ts): cid for cid, ts in field_confirmations(onto, fid, logs)}

    run = SFCRunner(eng)
    op_rows = []
    n = len(wide)
    for i in range(n):
        if i == start_s:
            run.start(float(i))
        if i >= start_s:
            for r in by_sec.get(i, []):
                ev = run.on_op(float(i), r.tag, r.old_value, r.new_value)
                op_rows.append((r.id, ev))
            if i in confirms:
                run.confirm(confirms[i], float(i))
        eng.tick(float(i), {t: cols[t][i] for t in tags})
        if i >= start_s:
            run.tick()
        if run.finished:
            break

    to_ts = lambda s: None if s is None else (t0 + timedelta(seconds=s)).to_pydatetime()
    segs = [{**s.to_dict(), "start_ts": to_ts(s.start), "end_ts": to_ts(s.end)} for s in run.segments]
    # 自动策略标签：各轮第一个主导动作的多数
    firsts = [ev.symbol for _, ev in op_rows if ev.role == "leading" and ev.stage in ("A", "B", "C")]
    strat = None
    if firsts:
        strat = "fuel_first" if firsts.count("FUEL_UP") > firsts.count("FEED_UP") else "feed_first"
    return {"batch": b, "segments": segs, "ops": op_rows, "events": run.events, "aborted": run.aborted,
            "finished": run.finished, "strategy": strat, "onto_version": onto.version}


def save(con: sqlite3.Connection, r: dict) -> None:
    bid = r["batch"]["id"]
    con.execute("DELETE FROM segment WHERE batch_id=? AND auto_or_manual='auto'", (bid,))
    con.executemany(
        "INSERT INTO segment (batch_id, kind, code, parent, start_ts, end_ts, auto_or_manual, instance_of, onto_version)"
        " VALUES (?,?,?,?,?,?,?,?,?)",
        [(bid, s["kind"], s["code"], s["parent"], str(s["start_ts"]), str(s["end_ts"]) if s["end_ts"] else None,
          "auto", s["instance_of"], r["onto_version"]) for s in r["segments"]])
    con.executemany("UPDATE op_log SET symbol=?, loop_ref=? WHERE id=?",
                    [(ev.symbol, ev.loop, oid) for oid, ev in r["ops"]])
    segs = r["segments"]
    dur = lambda x: round((pd.Timestamp(x["end_ts"]) - pd.Timestamp(x["start_ts"])).total_seconds() / 60, 1)
    main_segs = [x for x in segs if x["kind"] != "round" and x["end_ts"]]
    rec = {
        "total_min": round(sum(dur(x) for x in main_segs if x["code"] != "PREP"), 1),
        "step_min": {x["code"]: dur(x) for x in main_segs},
        "rounds": {c: sum(1 for x in segs if x["kind"] == "round" and x["parent"] == c) for c in "ABCD"},
        "onto_version": r["onto_version"], "aborted": r["aborted"],
        "unsteady_ops": sum(1 for e in r["events"] if e["kind"] == "unsteady_op"),
    }
    stats = json.loads(r["batch"]["stats_json"] or "{}")
    stats["recognized"] = rec
    con.execute("UPDATE batch SET strategy_label=?, stats_json=? WHERE id=?",
                (r["strategy"], json.dumps(stats, ensure_ascii=False), bid))
    con.commit()


def compare(con: sqlite3.Connection, r: dict) -> dict:
    """与剧本真值对照：按 (类型, 编号) 配对，统计起止时刻偏差（秒）。"""
    bid = r["batch"]["id"]
    truth = {(x["kind"], x["code"]): x for x in
             (dict(y) for y in con.execute("SELECT * FROM truth_segment WHERE batch_id=?", (bid,)))}
    rec = {(s["kind"], s["code"]): s for s in r["segments"]}
    devs, missing, extra = [], sorted(set(truth) - set(rec)), sorted(set(rec) - set(truth))
    worst = (0.0, None)
    for k in set(truth) & set(rec):
        tt, rr = truth[k], rec[k]
        for side in ("start_ts", "end_ts"):
            if k == ("step", "PREP") and side == "start_ts":
                continue                               # 步序 1–12 的开始只看日志，不计入
            if tt[side] is None or rr[side] is None:
                continue
            d = abs((pd.Timestamp(rr[side]) - pd.Timestamp(tt[side])).total_seconds())
            devs.append(d)
            if d > worst[0]:
                worst = (d, f"{k[1]}.{side[:-3]}")
    return {"batch": bid, "n": len(devs), "mean_dev_s": round(float(np.mean(devs)), 2) if devs else None,
            "max_dev_s": worst[0], "worst": worst[1], "missing": missing, "extra": extra,
            "rounds_truth": sum(1 for k in truth if k[0] == "round"),
            "rounds_rec": sum(1 for k in rec if k[0] == "round")}


def recognize_in_worker(args) -> dict:
    """进程池任务：只读库，结果由主进程写。"""
    db_path, bid, onto, ts_dir = args
    con = store.connect(db_path)
    try:
        return recognize_batch(con, bid, onto, ts_dir=ts_dir)
    finally:
        con.close()


def recognize_all(con, ts_dir=None, ids: list[str] | None = None, progress=None, db_path=None, workers: int = 4):
    """识别并入库，按批次顺序逐个产出 (批次号, 识别结果)。多批次时并行识别。"""
    V.publish(con, note="识别前同步本体定义")       # 定义有变化才生成新版本
    onto = V.load_version(con)
    ids = ids or [x["id"] for x in con.execute("SELECT id FROM batch ORDER BY start_ts")]
    def finish(i, r):
        save(con, r)
        if progress:
            progress(i, len(ids))
        return ids[i - 1], r

    done = 0
    if workers > 1 and len(ids) > 1:
        try:
            with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
                                     initializer=pool_worker_init, initargs=(os.getpid(),)) as ex:
                for r in ex.map(recognize_in_worker, [(db_path, b, onto, ts_dir) for b in ids]):
                    done += 1
                    yield finish(done, r)
            return
        except BrokenProcessPool:                  # 不允许再启子进程时，剩下的退回串行
            pass
    for i in range(done + 1, len(ids) + 1):
        yield finish(i, recognize_batch(con, ids[i - 1], onto, ts_dir=ts_dir))


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--batch")
    ap.add_argument("--db")
    a = ap.parse_args(argv)
    con = store.connect(a.db)
    ts_dir = Path(a.db).parent / "ts" if a.db else None     # 时序文件与数据库同目录（--db 指向别处时不读默认 data/ts）
    all_devs = []
    t = time.time()
    for bid, r in recognize_all(con, ts_dir, [a.batch] if a.batch else None, db_path=a.db):
        c = compare(con, r)
        all_devs.append((c["mean_dev_s"], c["n"]))
        b = r["batch"]
        print(f"  {bid:11s} {b['result']:8s} 策略 自动={r['strategy'] or '-':10s} 轮 {c['rounds_rec']:2d}/{c['rounds_truth']:2d}"
              f"  平均偏差 {c['mean_dev_s']:5.1f} s  最大 {c['max_dev_s']:5.0f} s ({c['worst']})"
              + (f"  缺 {c['missing']}" if c["missing"] else "") + (f"  多 {c['extra']}" if c["extra"] else "")
              + ("  [中止]" if r["aborted"] else ""))
    print(f"用时 {time.time() - t:.0f} s")
    tot = sum(m * n for m, n in all_devs if m is not None) / max(1, sum(n for m, n in all_devs if m is not None))
    print(f"全部批次边界平均偏差 {tot:.2f} s（验收要求 < 60 s）")


if __name__ == "__main__":
    main()
