"""历史案例参照与兜底（概要设计 v0.3 §3.3.5）。

把当前所处的循环块和最近一段过程，与参考批次中的历史片段比较：
- 筛选：循环块相同；原料、投料类型等工况标签相同（config `cases.filter`）；
  可选同一炉号；按负荷进度对齐（轮开始时负荷相差不超过 `load_tol`）；
- 相似度：燃料气热值、燃料气压力、原料压力等工况差，加上最近几分钟
  COT、进料、燃料（QIC 输出）的局部走势（DTW）；
- 展示：当时所处状态、内操做了什么、之后几分钟的响应，可跳到批次详情。

案例库只用专家定为“参考”的批次（与经验提取同一口径），按数据库 + 本体版本缓存。
"""
from __future__ import annotations

import json
import math
import sqlite3
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from ..offline import data as D
from ..ontology.model import Ontology
from ..store import db as store
from ..store.timeseries import read_wide

_CACHE: dict[tuple, "CaseLibrary"] = {}


def dtw(a: np.ndarray, b: np.ndarray, band: int) -> float:
    """带 Sakoe-Chiba 窗的 DTW，返回沿最优路径的平均距离。"""
    n, m = len(a), len(b)
    if not n or not m:
        return math.inf
    D_ = np.full((n + 1, m + 1), np.inf)
    D_[0, 0] = 0.0
    L = np.zeros((n + 1, m + 1))
    for i in range(1, n + 1):
        lo, hi = max(1, i - band), min(m, i + band)
        for j in range(lo, hi + 1):
            c = abs(a[i - 1] - b[j - 1])
            k = min((D_[i - 1, j], 0), (D_[i, j - 1], 1), (D_[i - 1, j - 1], 2))[1]
            prev = (i - 1, j) if k == 0 else (i, j - 1) if k == 1 else (i - 1, j - 1)
            D_[i, j] = c + D_[prev]
            L[i, j] = L[prev] + 1
    return float(D_[n, m] / max(L[n, m], 1))


def _resample(s: pd.Series, t0: pd.Timestamp, t1: pd.Timestamp, step: int) -> list[float]:
    s = s.loc[t0:t1]
    if s.empty:
        return []
    return [float(x) for x in s.resample(f"{step}s").mean().dropna().to_numpy()]


class CaseLibrary:
    def __init__(self, con: sqlite3.Connection, onto: Ontology, cfg: dict, ts_dir: Path):
        self.cfg = cfg
        self.cases: list[dict] = []
        use = set(cfg["usage"])
        say = D.offline_config()["extract"]["symbol_text"]
        res = D.Resolver(onto)
        per = {e: res.per_hearth(e) for e in ("h.cot_avg", "h.feed_pv", "h.qic_op", "h.fg_p", "h.feed_p")}
        tags = sorted({k for d in per.values() for ks in d.values() for k in ks})
        pre, post, step = int(cfg["pre_s"]), int(cfg["post_s"]), int(cfg["step_s"])
        rows = con.execute("SELECT b.*, r.usage FROM batch b JOIN batch_review r ON r.batch_id=b.id ORDER BY b.start_ts")
        for b in [dict(x) for x in rows]:
            if b["usage"] not in use or not (Path(ts_dir) / f"{b['id']}.parquet").exists():
                continue
            wide = read_wide(b["id"], tags, ts_dir=ts_dir)
            hs = sorted(per["h.cot_avg"])
            cot = wide[[per["h.cot_avg"][h][0] for h in hs]].mean(axis=1)
            feed = wide[[k for h in hs for k in per["h.feed_pv"][h]]].sum(axis=1)
            qic = wide[[per["h.qic_op"][h][0] for h in hs]].mean(axis=1)
            fg = pd.concat([wide[per["h.fg_p"][h]].median(axis=1) for h in hs], axis=1).mean(axis=1)
            fp = pd.concat([wide[per["h.feed_p"][h]].median(axis=1) for h in hs], axis=1).mean(axis=1)
            conds = json.loads(b.get("cond_json") or "{}")
            for r in D.round_features(con, b["id"], onto, wide=wide, ts_dir=ts_dir):
                st = pd.Timestamp(r["start_ts"])
                pre_w = {k: _resample(s, st - pd.Timedelta(seconds=pre), st, step)
                         for k, s in (("cot", cot), ("feed", feed), ("qic", qic))}
                pc = _resample(cot, st, st + pd.Timedelta(seconds=post), step)
                at = lambda s: float(s.loc[:st].iloc[-1]) if len(s.loc[:st]) else float("nan")
                self.cases.append({
                    "batch": b["id"], "furnace": b["furnace"], "round": r["round"], "block": r["block"], "no": r["no"],
                    "segment_id": r["segment_id"], "start_ts": r["start_ts"], "load": r["load_start"],
                    "hv": b["hv"], "hv_level": b["hv_level"], "tags": conds,
                    "cond": {"hv": b["hv"], "fg_p": at(fg), "feed_p": at(fp), "cot": at(cot)},
                    "pre": pre_w,
                    "did": {"skeleton": "→".join(say.get(s, s) for s in r["skeleton"]), "feed_step": r["feed_step"],
                            "fuel_delta": r["fuel_delta"], "fuel_delay_s": r["fuel_delay_s"]},
                    "response": {"cot_drop_max": r["cot_drop_max"], "cot_min": r["cot_min"], "settle_min": r["settle_min"],
                                 "post_cot": [round(x - pc[0], 2) for x in pc] if pc else []},
                })

    @classmethod
    def get(cls, db_path, onto: Ontology, cfg: dict) -> "CaseLibrary":
        db_path = Path(db_path) if db_path else store.DATA_DIR / "demo.db"     # None = 默认库（与 store.connect 一致）
        con = sqlite3.connect(db_path)
        con.row_factory = sqlite3.Row
        try:
            try:
                refs = tuple(r[0] for r in con.execute("SELECT batch_id FROM batch_review WHERE usage IN (%s) ORDER BY batch_id"
                                                       % ",".join("?" * len(cfg["usage"])), list(cfg["usage"])))
            except sqlite3.OperationalError:
                refs = ()
            key = (str(db_path.resolve()), onto.version, refs)
            lib = _CACHE.get(key)
            if lib is None:
                lib = cls(con, onto, cfg, db_path.parent / "ts") if refs else cls.empty(cfg)
                _CACHE[key] = lib
            return lib
        finally:
            con.close()

    @classmethod
    def empty(cls, cfg: dict) -> "CaseLibrary":
        lib = cls.__new__(cls)
        lib.cfg, lib.cases = cfg, []
        return lib

    # ---------------------------------------------------------------- search
    def search(self, block: str, now: dict[str, Any], furnace: str | None = None) -> list[dict]:
        c = self.cfg
        sc, w = c["scales"], c["weights"]
        band = max(1, int(c.get("dtw_band", 6)))
        out = []
        for k in self.cases:
            if k["block"] != block:
                continue
            if c.get("same_furnace") and furnace and k["furnace"] != furnace:
                continue
            if any(now["tags"].get(f) is not None and k["tags"].get(f) is not None and now["tags"][f] != k["tags"][f]
                   for f in c["filter"]):
                continue
            if k["load"] is None or now["load"] is None or abs(k["load"] - now["load"]) > c["load_tol"]:
                continue
            dc = [abs(now["cond"][x] - k["cond"][x]) / sc[x] for x in ("hv", "fg_p", "feed_p", "cot")
                  if not (np.isnan(now["cond"].get(x, np.nan)) or np.isnan(k["cond"].get(x, np.nan)))]
            d_cond = float(np.mean(dc)) if dc else 1.0
            dt = []
            for x in ("cot", "feed", "qic"):
                a, b = np.array(now["pre"].get(x) or []), np.array(k["pre"].get(x) or [])
                if len(a) >= 3 and len(b) >= 3:      # 比较走势：相对窗口末端（当前 / 轮开始时刻）的偏差
                    dt.append(dtw((a - a[-1]) / sc[x], (b - b[-1]) / sc[x], band))
            d_trend = float(np.mean(dt)) if dt else 1.0
            d_load = abs(k["load"] - now["load"]) / sc["load"]
            d = w["cond"] * d_cond + w["trend"] * d_trend + w["load"] * d_load
            sim = math.exp(-d)
            if sim < c["min_similarity"]:
                continue
            out.append({"batch": k["batch"], "round": k["round"], "block": k["block"], "no": k["no"],
                        "segment_id": k["segment_id"], "start_ts": k["start_ts"], "similarity": round(sim, 2),
                        "state": {"load": k["load"], "hv": k["hv"], "hv_level": k["hv_level"],
                                  "cot": round(k["cond"]["cot"], 1), "fg_p": round(k["cond"]["fg_p"], 1),
                                  "feed_p": round(k["cond"]["feed_p"], 3), **k["tags"]},
                        "did": k["did"], "response": k["response"],
                        "distance": {"cond": round(d_cond, 2), "trend": round(d_trend, 2), "load": round(d_load, 2)}})
        out.sort(key=lambda x: -x["similarity"])
        return out[: c["top_k"]]
