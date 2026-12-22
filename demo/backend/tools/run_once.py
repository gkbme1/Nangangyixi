"""Run one simulated charge from hot standby to full load and plot it (开发步骤 1).

    python -m backend.tools.run_once --hv 1.0 --out out/run1
    python -m backend.tools.run_once --hv 0.9 --strategy fuel_first
    python -m backend.tools.run_once --header 0.45 --qic-mode 0 --mistake 2 --mistake-factor 3   # 联锁停车
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

import matplotlib

import logging

matplotlib.use("Agg")
logging.getLogger("matplotlib.font_manager").setLevel(logging.ERROR)
import matplotlib.pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from ..operator_bot.bot import OperatorBot, Style, load_operator_config, run_batch  # noqa: E402
from ..sim.model import FurnaceSim, vote  # noqa: E402

plt.rcParams["font.sans-serif"] = ["WenQuanYi Zen Hei", "Noto Sans CJK SC", "Microsoft YaHei", "SimHei", "DejaVu Sans"]
plt.rcParams["axes.unicode_minus"] = False

STEP_COLORS = {"PREP": "#d9d9d9", "13": "#fde0c5", "A": "#cfe3f7", "17": "#e3d7f2", "18": "#f7d4e5",
               "B": "#c9ead7", "19": "#f2e8c4", "C": "#f8cfcf", "D": "#d3ecef", "21": "#e6e6c6"}


def plot(sim: FurnaceSim, bot: OperatorBot, path: Path, title: str) -> None:
    df = sim.history()
    t = (df.index - df.index[0]).total_seconds() / 60.0
    tm = sim.tm
    fig, axes = plt.subplots(6, 1, figsize=(15, 17), sharex=True)
    hs = sim.cfg["hearths"]

    def band(ax):
        for s in bot.segments:
            if s.kind in ("step", "loop") and s.start is not None and s.end is not None:
                ax.axvspan(s.start / 60, s.end / 60, color=STEP_COLORS.get(s.code, "#eee"), alpha=0.6, lw=0)
            if s.kind == "round" and s.start is not None:
                ax.axvline(s.start / 60, color="#555", lw=0.6, ls=":")

    ax = axes[0]
    band(ax)
    for h in hs:
        ax.plot(t, df[tm.hearth[h]["feed_pv"]], label=f"进料 {h} (t/h)")
    ax2 = ax.twinx()
    load = sum(df[tm.hearth[h]["feed_pv"]] for h in hs) / (sim.m["design_feed_per_hearth"] * len(hs)) * 100
    ax2.plot(t, load, "k--", lw=0.8, label="负荷 %")
    ax2.set_ylim(0, 110)
    ax.set_ylabel("进料")
    ax.legend(loc="upper left")
    ax2.legend(loc="upper right")
    for s in bot.segments:
        if s.kind in ("step", "loop") and s.start is not None and s.end is not None:
            ax.text((s.start + s.end) / 120, ax.get_ylim()[1] * 0.92, s.code, ha="center", fontsize=9)

    ax = axes[1]
    band(ax)
    for h in hs:
        ax.plot(t, df[tm.hearth[h]["cot_avg"]], label=f"COT {h}")
    ax.axhline(780, color="r", lw=0.6, ls="--")
    ax.axhline(800, color="r", lw=0.6, ls="--")
    ax.set_ylabel("COT ℃")
    ax.legend(loc="upper left")

    ax = axes[2]
    band(ax)
    for h in hs:
        ax.plot(t, df[tm.hearth[h]["qic_op"]], label=f"QIC OP {h} (%)")
        fg = df[tm.hearth[h]["fg_p"]].median(axis=1)
        ax.plot(t, fg / 2, lw=0.8, alpha=0.7, label=f"FG_P {h} /2 (kPa)")
        ax.plot(t, df[f"SIM.{h}.lit"], lw=1, label=f"已点燃二级喷枪 {h}")
    ax.set_ylabel("燃料")
    ax.legend(loc="upper left", fontsize=8, ncol=3)

    ax = axes[3]
    band(ax)
    ax.plot(t, df[tm.shared["header_p"]], label="原料总管压力")
    for h in hs:
        ax.plot(t, df[tm.hearth[h]["feed_p"]].median(axis=1), lw=0.8, label=f"原料压力表决 {h}")
    ax.plot(t, df[tm.affected["feed_p"]].median(axis=1), lw=0.8, label="另一台炉原料压力")
    ax.axhline(0.35, color="r", lw=0.8, ls="--", label="LL 0.35")
    ax.axhline(0.42, color="orange", lw=0.8, ls="--", label="L 0.42")
    ax.set_ylabel("MPa")
    ax.legend(loc="lower left", fontsize=8, ncol=3)

    ax = axes[4]
    band(ax)
    for h in hs:
        ax.plot(t, df[[tm.coil[c]["coil_ds"] for c in sim.cfg["coils"][h]]].mean(axis=1), label=f"DS/组 {h}")
    ax.set_ylabel("DS kg/h")
    ax.legend(loc="upper left")

    ax = axes[5]
    band(ax)
    f = tm.furnace
    ax.plot(t, df[f["o2"]], label="O2 %")
    ax.plot(t, df[f["nox"]] / 10, label="NOx /10")
    ax.set_ylabel("O2 / NOx")
    ax3 = ax.twinx()
    ax3.plot(t, df[f["vhs"]].median(axis=1), "m", lw=0.8, label="VHS ℃")
    ax3.axhline(535, color="m", lw=0.6, ls="--")
    ax.legend(loc="upper left")
    ax3.legend(loc="upper right")
    ax.set_xlabel("模拟时间 (min)")
    fig.suptitle(title)
    fig.tight_layout()
    fig.savefig(path, dpi=110)
    plt.close(fig)


def summarize(sim: FurnaceSim, bot: OperatorBot) -> dict:
    df = sim.history()
    tm = sim.tm
    hs = sim.cfg["hearths"]
    rounds = [s for s in bot.segments if s.kind == "round"]
    start = next((s.start for s in bot.segments if s.code == "13"), None)
    end = bot.done_t
    run_mask = df[tm.furnace["mode"]] == 1
    feed_p_min = min(float(df.loc[run_mask, tm.hearth[h]["feed_p"]].median(axis=1).min()) for h in hs) if run_mask.any() else None
    return {
        "result": "trip" if sim.tripped else ("partial_trip" if sim.partial_tripped else "normal"),
        "trips": [{"ts": str(x.ts), "interlock": x.interlock, "name": x.name, "kind": x.kind} for x in sim.trips],
        "charge_minutes": round((end - start) / 60, 1) if start and end else None,
        "rounds": {b: sum(1 for r in rounds if r.parent == b) for b in "ABCD"},
        "steps": [{"code": s.code, "kind": s.kind, "min": round((s.end - s.start) / 60, 1)}
                  for s in bot.segments if s.kind != "round" and s.start is not None and s.end is not None],
        "cot_min_during_charge": round(float(min(df[tm.hearth[h]["cot_avg"]].iloc[int(start or 0):].min() for h in hs)), 1),
        "feed_p_min": round(feed_p_min, 3) if feed_p_min is not None else None,
        "op_log_entries": len(sim.op_log),
        "alarms": len(sim.alarms),
    }


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--hv", type=float, default=1.0)
    ap.add_argument("--header", type=float, default=None, help="原料总管基准压力 MPa")
    ap.add_argument("--qic-mode", type=int, default=1, help="1=自动 0=手动")
    ap.add_argument("--strategy", default="feed_first")
    ap.add_argument("--feed-step", type=float, default=2.0)
    ap.add_argument("--fuel-ratio", type=float, default=2.4)
    ap.add_argument("--fuel-delay", type=float, default=30)
    ap.add_argument("--mistake", type=int, default=None, help="循环块 A 第几轮调过头")
    ap.add_argument("--mistake-factor", type=float, default=2.5)
    ap.add_argument("--random-style", action="store_true")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--standby", type=float, default=600)
    ap.add_argument("--post", type=float, default=600)
    ap.add_argument("--out", default="out/run")
    a = ap.parse_args(argv)

    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    sim = FurnaceSim(hv=a.hv, header_base=a.header, qic_mode=a.qic_mode, seed=a.seed)
    if a.random_style:
        style = Style.random(np.random.default_rng(a.seed), load_operator_config(), strategy=a.strategy)
    else:
        style = Style(strategy=a.strategy, feed_step=a.feed_step, fuel_ratio=a.fuel_ratio, fuel_delay=a.fuel_delay,
                      mistake_round=a.mistake, mistake_factor=a.mistake_factor)
    bot = OperatorBot(sim, style, seed=a.seed, standby_s=a.standby, post_s=a.post)
    run_batch(sim, bot)

    summary = summarize(sim, bot)
    summary["style"] = style.__dict__
    (out / "summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    (out / "truth.json").write_text(json.dumps(bot.truth(), ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    sim.op_log_frame().to_csv(out / "op_log.csv", index=False, encoding="utf-8-sig")
    sim.alarm_frame().to_csv(out / "alarms.csv", index=False, encoding="utf-8-sig")
    sim.history().to_parquet(out / "timeseries.parquet")
    plot(sim, bot, out / "trend.png",
         f"F-001 投料模拟  HV={a.hv}  策略={style.strategy}  结果={summary['result']}")
    print(json.dumps(summary, ensure_ascii=False, indent=2, default=str))


if __name__ == "__main__":
    main()
