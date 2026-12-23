"""Generate the historical batches (开发步骤 2) in one command:

    python -m backend.tools.gen_history            # → data/demo.db, data/ts/*.parquet, data/history_overview.png

Every batch: 30 min hot standby, charge driven by the simulated operator with the
scenario's style, 30 min at full load (or after the trip). Ground-truth step /
loop / round boundaries go to table truth_segment.
"""
from __future__ import annotations

import argparse
import json
import logging
import multiprocessing
import os
import time
from concurrent.futures import ProcessPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

import numpy as np
import yaml

from ..operator_bot.bot import OperatorBot, Style, load_operator_config, run_batch
from ..sim.config import CONFIG_DIR
from ..sim.model import FurnaceSim
from ..procs import pool_worker_init
from ..store import db as store
from ..store.timeseries import write_batch


def load_scenarios(path: Path | None = None) -> dict:
    with open(path or CONFIG_DIR / "scenarios.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def hv_level(hv: float, lv: dict) -> str:
    return "低" if hv < lv["low"] else ("高" if hv > lv["high"] else "正常")


def plan_dates(hist: dict) -> list[datetime]:
    n = len(hist["batches"])
    end = datetime.fromisoformat(hist["end_date"])
    span_days = hist["span_months"] * 30.4
    rng = np.random.default_rng(7)
    out = []
    for i in range(n):
        day = end - timedelta(days=span_days * (1 - (i + 0.5) / n) + float(rng.uniform(-8, 8)))
        out.append(day.replace(hour=int(rng.integers(8, 15)), minute=int(rng.integers(0, 60)), second=0))
    return out


def _batch_id(d: datetime, used: set[str]) -> str:
    bid = f"B-{d:%Y-%m}"
    k = 2
    while bid in used:
        bid = f"B-{d:%Y-%m}-{k}"
        k += 1
    used.add(bid)
    return bid


def run_one(args) -> dict:
    """在子进程中跑一个批次，写 parquet，返回写库所需的数据。"""
    bid, spec, start_dt, hist, ts_dir = args
    ocfg = load_operator_config()
    ocfg["styles"]["mistake_prob"] = 0.0           # 调过头只出现在剧本指定的批次
    standby, post = hist["standby_s"], hist["post_s"]
    sim = FurnaceSim(hv=spec["hv"], header_base=spec.get("header_base"), qic_mode=spec.get("qic_mode"),
                     seed=spec["seed"], start_ts=start_dt - timedelta(seconds=standby))
    style = Style.random(np.random.default_rng(spec["seed"]), ocfg, **spec.get("style", {}))
    bot = OperatorBot(sim, style, seed=spec["seed"], ocfg=ocfg, standby_s=standby, post_s=post)
    run_batch(sim, bot)

    wide = sim.history()
    wide = wide[[c for c in wide.columns if not c.startswith("SIM.")]]
    write_batch(bid, wide, sim.quality, ts_dir)

    truth = bot.truth()
    tm = sim.tm
    s13 = next(s for s in bot.segments if s.code == "13")
    t0 = s13.start
    t1 = bot.done_t
    real_trips = [x for x in sim.trips if x.kind != "cut_nh3"]
    hs = sim.cfg["hearths"]
    seg = wide.iloc[int(t0):int(t1) + 1]
    cot_min = float(min(seg[tm.hearth[h]["cot_avg"]].min() for h in hs))
    feed_p_min = float(min(seg[tm.hearth[h]["feed_p"]].median(axis=1).min() for h in hs))
    reworked = any(e["kind"] == "rework" for e in bot.events)
    result = "trip" if real_trips else ("abnormal" if reworked or cot_min < 760 else "normal")
    rounds = [s for s in bot.segments if s.kind == "round"]
    stats = {
        "total_min": round((t1 - t0) / 60, 1),
        "step_min": {s.code: round((s.end - s.start) / 60, 1) for s in bot.segments
                     if s.kind != "round" and s.end is not None},
        "rounds": {b: sum(1 for r in rounds if r.parent == b) for b in "ABCD"},
        "rounds_total": len(rounds),
        "cot_min": round(cot_min, 1),
        "cot_max_drop": round(790 - cot_min, 1),
        "feed_p_min": round(feed_p_min, 3),
        "feed_p_margin_min": round(feed_p_min - 0.35, 3),
        "alarms": len(sim.alarms),
        "op_logs": len(sim.op_log),
    }
    batch = {
        "id": bid, "furnace": hist["furnace"],
        "start_ts": sim.start_ts + timedelta(seconds=t0), "end_ts": sim.start_ts + timedelta(seconds=t1),
        "window_start_ts": sim.start_ts, "window_end_ts": sim.ts,
        "result": result, "trip_cause": real_trips[0].name if real_trips else None,
        "hv": spec["hv"], "hv_level": hv_level(spec["hv"], hist["hv_levels"]),
        "strategy_label": None, "scenario_kind": spec["kind"],
        "conditions": {**hist.get("conditions", {}), **spec.get("conditions", {})},
        "style": style.__dict__, "stats": stats,
    }
    return {"batch": batch, "op_log": sim.op_log, "alarms": sim.alarms, "trips": sim.trips, "truth": truth}


def overview_plot(results: list[dict], path: Path) -> None:
    import matplotlib
    matplotlib.use("Agg")
    logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
    import matplotlib.pyplot as plt
    from matplotlib.patches import Patch
    from .run_once import STEP_COLORS
    plt.rcParams["font.sans-serif"] = ["WenQuanYi Zen Hei", "Noto Sans CJK SC", "Microsoft YaHei", "SimHei"]
    plt.rcParams["axes.unicode_minus"] = False
    res_color = {"normal": "#2e7d32", "abnormal": "#ef6c00", "trip": "#c62828"}
    fig, ax = plt.subplots(figsize=(15, 0.55 * len(results) + 1.5))
    for i, r in enumerate(results):
        b = r["batch"]
        y = len(results) - 1 - i
        t0 = b["start_ts"]
        for s in r["truth"]:
            if s["start_ts"] is None or s["end_ts"] is None:
                continue
            x0 = (s["start_ts"] - t0).total_seconds() / 60
            x1 = (s["end_ts"] - t0).total_seconds() / 60
            if s["kind"] in ("step", "loop") and s["code"] != "PREP":
                ax.barh(y, x1 - x0, left=x0, height=0.7, color=STEP_COLORS.get(s["code"], "#ddd"), edgecolor="none")
            elif s["kind"] == "round":
                ax.plot([x0, x0], [y - 0.35, y + 0.35], color="#444", lw=0.5)
        st = b["stats"]
        ax.text(-3, y, f"{b['id']}  HV {b['hv']:.2f}({b['hv_level']})  {b['style']['strategy']}",
                ha="right", va="center", fontsize=9)
        ax.text(st["total_min"] + 2, y, f"{b['result']}  {st['total_min']} min  {st['rounds_total']} 轮",
                va="center", fontsize=9, color=res_color[b["result"]])
    ax.set_yticks([])
    ax.set_xlabel("自通料起的时间 (min)")
    ax.set_title("历史批次总览（剧本真值）：色带 = 步/循环块，竖线 = 轮起点")
    ax.legend(handles=[Patch(color=c, label=k) for k, c in STEP_COLORS.items() if k != "PREP"],
              ncol=9, loc="upper center", bbox_to_anchor=(0.5, -0.08), fontsize=8)
    ax.set_xlim(left=0)
    fig.subplots_adjust(left=0.27, right=0.93)
    fig.savefig(path, dpi=110, bbox_inches="tight")
    plt.close(fig)


def generate(data: Path, workers: int = 4, progress=None) -> tuple[list[dict], str, bool]:
    """跑全部历史批次并写库，发布初始本体版本。progress(已完成, 总数)。返回 (批次结果, 本体版本, 是否新发布)。"""
    data = Path(data)
    data.mkdir(parents=True, exist_ok=True)
    hist = load_scenarios()["history"]
    dates = plan_dates(hist)
    used: set[str] = set()
    jobs = [(_batch_id(d, used), spec, d, hist, data / "ts") for spec, d in zip(hist["batches"], dates)]

    results = []
    with ProcessPoolExecutor(max_workers=workers, mp_context=multiprocessing.get_context("spawn"),
                             initializer=pool_worker_init, initargs=(os.getpid(),)) as ex:
        for r in ex.map(run_one, jobs):
            results.append(r)
            if progress:
                progress(len(results), len(jobs))
    con = store.connect(data / "demo.db")
    store.clear_batches(con)                      # 只清批次相关数据，保留本体版本与经验
    for r in results:
        store.save_batch(con, r["batch"], r["op_log"], r["alarms"], r["trips"], r["truth"])
    from ..ontology.versions import publish
    ver, created = publish(con, note="初始版本（由 config/ontology 加载）")
    con.close()
    return results, ver, created


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--data", default=str(store.DATA_DIR))
    ap.add_argument("--workers", type=int, default=4)
    a = ap.parse_args(argv)
    data = Path(a.data)
    t = time.time()
    results, ver, created = generate(data, a.workers)
    overview_plot(results, data / "history_overview.png")

    print(f"生成 {len(results)} 个批次，用时 {time.time() - t:.0f} s → {data / 'demo.db'}")
    for r in results:
        b, s = r["batch"], r["batch"]["stats"]
        print(f"  {b['id']:12s} {b['scenario_kind']:8s} {b['result']:8s} HV={b['hv']:.2f}({b['hv_level']}) "
              f"{b['style']['strategy']:10s} {s['total_min']:6.1f} min  轮 {s['rounds']}  "
              f"COTmin {s['cot_min']}  Pmin {s['feed_p_min']}  报警 {s['alarms']}  日志 {s['op_logs']}"
              + (f"  停车: {b['trip_cause']}" if b["trip_cause"] else ""))
    print(f"本体版本：{ver}" + ("（新发布）" if created else "（无变化）"))


if __name__ == "__main__":
    main()
