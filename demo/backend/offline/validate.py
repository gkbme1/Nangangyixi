"""Replay validation and publish (开发说明 §8.6, §8.5-7).

The candidate version (definitions + published + confirmed experiences) is
replayed over every batch with the same recognition used offline/online:

- boundary deviation against manual boundaries where they exist, else the
  scenario ground truth (must be < validate.max_mean_dev_s to publish);
- for each historical round, the suggestion the candidate would give
  (§7.5 matching) vs. what the operator actually did, compared with the
  current version;
- which historical problem rounds the candidate's risk patterns flag;
- how many recognized boundaries change vs. the stored results.

    python -m backend.offline.validate            # 只验证
    python -m backend.offline.validate --publish  # 验证通过则发布
"""
from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
import sqlite3
import time
from concurrent.futures import ProcessPoolExecutor
from concurrent.futures.process import BrokenProcessPool
from datetime import datetime
from pathlib import Path

import numpy as np
import pandas as pd

from ..engine import advice
from ..engine.expr import Engine
from ..ontology import versions as V
from ..ontology.model import Ontology
from ..procs import pool_worker_init
from ..store import db as store
from ..store import timeseries
from . import data as D
from . import experience as X
from . import situation as SI
from .recognize import compare, recognize_batch, recognize_in_worker, save


def replay(con: sqlite3.Connection, onto: Ontology, db_path=None, workers: int = 4) -> list[dict]:
    ids = [r["id"] for r in con.execute("SELECT id FROM batch ORDER BY start_ts")]
    ts_dir = timeseries.TS_DIR
    if workers <= 1:
        return [recognize_batch(con, b, onto, ts_dir=ts_dir) for b in ids]
    try:
        with ProcessPoolExecutor(max_workers=workers, mp_context=mp.get_context("spawn"),
                                 initializer=pool_worker_init, initargs=(os.getpid(),)) as ex:
            return list(ex.map(recognize_in_worker, [(db_path, b, onto, ts_dir) for b in ids]))
    except BrokenProcessPool:                  # 宿主进程不允许再启子进程时退回串行
        return [recognize_batch(con, b, onto, ts_dir=ts_dir) for b in ids]


def _reference(con: sqlite3.Connection, bid: str) -> dict:
    """参照边界：有人工修正的用人工，其余用剧本真值。"""
    ref = {(x["kind"], x["code"]): dict(x) for x in con.execute("SELECT * FROM truth_segment WHERE batch_id=?", (bid,))}
    for m in con.execute("SELECT * FROM segment WHERE batch_id=? AND auto_or_manual='manual'", (bid,)):
        ref[(m["kind"], m["code"])] = {**dict(m), "manual": True}
    return ref


def _boundary(con, r) -> dict:
    c = compare(con, r)
    ref = _reference(con, r["batch"]["id"])
    n_manual = sum(1 for v in ref.values() if v.get("manual"))
    if n_manual:                                   # 人工边界覆盖真值后重算
        devs = []
        rec = {(s["kind"], s["code"]): s for s in r["segments"]}
        for k in set(ref) & set(rec):
            for side in ("start_ts", "end_ts"):
                if k == ("step", "PREP") and side == "start_ts":
                    continue
                if ref[k][side] and rec[k][side]:
                    devs.append(abs((pd.Timestamp(rec[k][side]) - pd.Timestamp(ref[k][side])).total_seconds()))
        c["mean_dev_s"] = round(float(np.mean(devs)), 2) if devs else None
        c["n"] = len(devs)
    c["manual"] = n_manual
    return c


def _changed_vs_stored(con, r) -> int:
    stored = {(s["kind"], s["code"]): s for s in
              (dict(x) for x in con.execute("SELECT * FROM segment WHERE batch_id=? AND auto_or_manual='auto'", (r["batch"]["id"],)))}
    n = 0
    for s in r["segments"]:
        o = stored.get((s["kind"], s["code"]))
        if o is None:
            n += 1
            continue
        for side in ("start_ts", "end_ts"):
            if (o[side] is None) != (s[side] is None) or (o[side] and abs(
                    (pd.Timestamp(o[side]) - pd.Timestamp(s[side])).total_seconds()) > 1):
                n += 1
                break
    return n + max(0, len(stored) - len(r["segments"]))


def _ctx(cfg: dict, r: dict) -> dict:
    """历史轮的匹配上下文：热值等级、负荷 + 工况标签。"""
    return {**{k: r.get(k) for k in cfg.get("scope_keys", []) if r.get(k) is not None},
            "round_index": r["no"], "hv_level": r["hv_level"], "hv_value": r.get("hv"), "load_pct": r["load_start"] or 0.0}


def _advice_eval(con, cand: Ontology, cur: Ontology | None) -> dict:
    """候选版本 vs 当前版本：每个历史正常轮的建议幅度与实际幅度的偏差；风险经验对问题轮的命中。"""
    cfg = D.offline_config()["extract"]
    rounds = X.all_rounds(con, cand)
    skip = set(cfg["exclude_round_labels"])
    use = set(cfg["usage_for_experience"])
    ec, ep = Engine(cand), (Engine(cur) if cur else None)
    pc, pp = SI.Primer(ec), (SI.Primer(ep) if ep else None)        # 条件用到信号时，取该轮开始前的历史数据
    out: dict[str, dict] = {}
    for blk in sorted({r["block"] for r in rounds}):
        rows = {"candidate": [], "current": [], "sources_c": {}, "sources_p": {}}
        for r in rounds:
            if r["block"] != blk or r.get("usage") not in use or r["label"] in skip:
                continue
            ctx = _ctx(cfg, r)
            key = "feed_step" if abs(r["feed_step"] or 0) > 1e-6 else "fuel_delta"
            for name, onto, eng, src in (("candidate", cand, ec, "sources_c"), ("current", cur, ep, "sources_p")):
                if onto is None:
                    continue
                (pc if eng is ec else pp).at(r)
                ch = advice.select(onto, blk, ctx, eng)
                if ch is None:
                    continue
                sug = ch.params.get(key)
                if key == "fuel_delta" and sug is None and "cot_step" in ch.params:
                    continue                                    # 默认规则 D 只给 COT 步长，无法与 QIC 调整量直接比较
                if sug is None:
                    continue
                rows[name].append(r[key] - sug)
                rows[src][ch.source.id] = rows[src].get(ch.source.id, 0) + 1
        st = lambda v: None if not v else {"n": len(v), "mae": round(float(np.mean(np.abs(v))), 2),
                                           "p25": round(float(np.percentile(v, 25)), 2),
                                           "median": round(float(np.median(v)), 2),
                                           "p75": round(float(np.percentile(v, 75)), 2)}
        out[blk] = {"param": "feed_step" if blk != "D" else "fuel_delta", "candidate": st(rows["candidate"]),
                    "current": st(rows["current"]), "sources_candidate": rows["sources_c"], "sources_current": rows["sources_p"]}
    hits = []
    for r, info in X._bad_rounds(con, rounds, skip):
        ctx = _ctx(cfg, r)
        pc.at(r)
        h = advice.risk_hits(cand, r["block"], ctx, {"feed_step": r["feed_up"]}, ec)
        hits.append({"batch": r["batch"], "round": r["round"], "kind": info["kind"], "feed_up": r["feed_up"],
                     "hit": [x.id for x in h]})
    from . import judge, ops, scope
    oe = cand.by_type("OpExperience")
    js = cand.by_type("StateJudgement")
    return {"blocks": out, "risk_hits": hits, "ops": ops.replay(con, cand, rounds, oe, scope.analyse(con, cand, rounds)) if oe else [], "judgements": [
        {**x, "name": cand[x["id"]].name, "advice": cand[x["id"]].attrs["advice"], "holdout": cand[x["id"]].attrs.get("holdout")}
        for x in (judge.replay(cand, rounds, js) if js else [])]}


def validate(con: sqlite3.Connection, db_path=None, workers: int | None = None, keep_results: bool = False) -> dict:
    cfg = D.offline_config()["validate"]
    t = time.time()
    from . import cases
    cases.migrate(con)                          # 旧版本确认过的单轮经验不再随版本发布
    cand = V.build_candidate(con)
    cand.version = "候选"
    cur_v = V.current_version(con)
    cur = V.load_version(con, cur_v) if cur_v else None
    results = replay(con, cand, db_path, workers or cfg["workers"])
    per = []
    for r in results:
        c = _boundary(con, r)
        c["changed_vs_stored"] = _changed_vs_stored(con, r)
        c["aborted"] = r["aborted"]
        per.append(c)
    n = sum(p["n"] for p in per if p["mean_dev_s"] is not None)
    mean = sum(p["mean_dev_s"] * p["n"] for p in per if p["mean_dev_s"] is not None) / max(1, n)
    working = X.list_items(con)
    new_exp = [w["id"] for w in working if w["status"] == "confirmed"]
    dropped = [w["id"] for w in working if w["status"] == "rejected" and cur and w["id"] in cur.objects]
    report = {
        "ts": datetime.now().isoformat(timespec="seconds"), "base_version": cur_v,
        "to_publish": new_exp, "to_withdraw": dropped,
        "experiences_in_candidate": sorted(o.id for o in cand.by_type("Experience", "RiskPattern", "StateJudgement", "OpExperience")),
        "boundary": {"mean_dev_s": round(mean, 2), "limit_s": cfg["max_mean_dev_s"], "batches": per,
                     "rounds_match": all(p["rounds_rec"] == p["rounds_truth"] for p in per) if per else False},
        "advice": _advice_eval(con, cand, cur),
        "elapsed_s": round(time.time() - t, 1),
    }
    report["passed"] = mean < cfg["max_mean_dev_s"]
    report["can_publish"] = report["passed"] and bool(new_exp or dropped)
    if keep_results:
        report["_results"] = results
    return report


def publish(con: sqlite3.Connection, db_path=None, workers: int | None = None, note: str = "") -> dict:
    rep = validate(con, db_path, workers, keep_results=True)
    results = rep.pop("_results")
    if not rep["can_publish"]:
        rep["published"] = None
        rep["reason"] = "回放验证未通过" if not rep["passed"] else "没有已确认或待撤回的经验"
        return rep
    note = note or f"发布经验 {', '.join(rep['to_publish']) or '-'}" + (f"；撤回 {', '.join(rep['to_withdraw'])}" if rep["to_withdraw"] else "")
    ver, created = V.publish(con, note=note)
    con.execute("UPDATE onto_object SET status='withdrawn' WHERE version=? AND status='rejected' AND id IN (%s)"
                % ",".join("?" * len(rep["to_withdraw"])), (V.WORKING, *rep["to_withdraw"])) if rep["to_withdraw"] else None
    con.commit()
    for r in results:                       # 识别结果改记新版本（离线 / 在线同一版本，§12）
        r["onto_version"] = ver
        save(con, r)
    rep["published"] = ver if created else None
    return rep


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--publish", action="store_true")
    ap.add_argument("--db")
    ap.add_argument("--workers", type=int)
    a = ap.parse_args(argv)
    con = store.connect(a.db)
    rep = (publish if a.publish else validate)(con, a.db, a.workers)
    b = rep["boundary"]
    print(f"基准版本 {rep['base_version']}；待发布 {rep['to_publish']}；用时 {rep['elapsed_s']} s")
    print(f"边界平均偏差 {b['mean_dev_s']} s（限值 {b['limit_s']} s）轮数一致 {b['rounds_match']} → {'通过' if rep['passed'] else '未通过'}")
    for blk, x in rep["advice"]["blocks"].items():
        f = lambda s: "—" if not s else f"MAE {s['mae']}（中位 {s['median']}，{s['p25']}～{s['p75']}，n={s['n']}）"
        print(f"  {blk} {x['param']}：候选 {f(x['candidate'])}  当前 {f(x['current'])}  候选来源 {x['sources_candidate']}")
    for h in rep["advice"]["risk_hits"]:
        print(f"  问题轮 {h['batch']} {h['round']}（{h['kind']}，提量 {h['feed_up']}）命中 {h['hit'] or '无'}")
    if a.publish:
        print(f"发布：{rep.get('published') or rep.get('reason')}")


if __name__ == "__main__":
    main()
