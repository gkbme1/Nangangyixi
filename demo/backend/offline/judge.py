"""动态判断型经验：界限从参考轮统计，历史逐秒回放检验。

一个阶段、一种做法（先提量 / 先加燃料）、一类动态状态对应一条 StateJudgement。
界限是历史范围的边缘，不是工艺限值：由专家确认或改写后才发布，在线只提示观察 / 等待 / 暂停。
"""
from __future__ import annotations

import math
from collections import defaultdict

import numpy as np
import pandas as pd

from ..engine import dynamic as DY
from ..engine.expr import Engine
from ..ontology.model import Ontology
from ..store.timeseries import read_wide
from . import data as D

STAT_TEXT = {"max": "历史最大值", "p25": "历史 P25"}


def cfg() -> dict:
    return D.offline_config()["dynamic"]


def _g(x: float) -> str:
    return f"{x:g}"


def feature(r: dict, name: str):
    if name == "feed_lag_s":                                # 先加燃料的做法：加燃料到提量的间隔
        return -r["fuel_delay_s"] if r.get("fuel_delay_s") is not None else None
    v = r.get(name)
    return None if name == "fuel_delay_s" and v is not None and v < 0 else v


def render(tpl: str, a: dict) -> str:
    """文字与表达式里的界限、常见范围都由统计值填入。"""
    b = a["bound"]
    return tpl.format(first=a["practice"], who=a["who"], bound=_g(b["value"]), unit=b["unit"],
                      p25=_g(b["stat"]["p25"]), p75=_g(b["stat"]["p75"]))


def items(onto: Ontology, good: list[dict], core, sources) -> list[dict]:
    """good：可用于经验的参考轮；core(r) 去掉伴随动作后的骨架。"""
    c, ec = cfg(), D.offline_config()["extract"]
    by: dict[tuple, list[dict]] = defaultdict(list)
    for r in good:
        by[(r["block"], core(r)[0])].append(r)
    out = []
    for (blk, first), rs in sorted(by.items()):
        if first not in c["practices"]:
            continue
        code, say = c["practices"][first]
        for kind, k in c["kinds"].items():
            if first not in k["practices"]:
                continue
            vals = [(r, float(v)) for r in rs if (v := feature(r, k["feature"])) is not None]
            nb = len({r["batch"] for r, _ in vals})
            if nb < ec["min_batches"] or len(vals) < c["min_rounds"]:
                continue
            xs = [v for _, v in vals]
            q = lambda p: round(float(np.percentile(xs, p)), 2)
            lim = max(xs) if k["stat"] == "max" else q(25)
            if lim <= 0:
                continue
            ev: dict[str, list[int]] = defaultdict(list)
            for r, _ in sorted(vals, key=lambda x: (x[0]["batch"], x[0]["no"])):
                ev[r["batch"]].append(r["no"])
            # 留一批次检验：界限只用其余批次统计时，这个批次里会有几轮被误提示
            miss = 0
            for b in ev:
                o = [v for r, v in vals if r["batch"] != b]
                if k["stat"] == "max" and o:
                    miss += sum(v > max(o) for r, v in vals if r["batch"] == b)
            a = {"bind_to": blk, "kind": kind, "practice": first, "who": f"循环块 {blk}，“{say}”做法", "acts_on": [], "advice": k["advice"], "log": k.get("log", True),
                 "bound": {"value": math.ceil(round(lim * 10, 6)) / 10, "unit": k["unit"], "source": STAT_TEXT[k["stat"]], "stat": {
                     "min": round(min(xs), 2), "p25": q(25), "median": q(50), "p75": q(75), "max": math.ceil(round(max(xs) * 10, 6)) / 10, "n": len(xs), "batches": nb}},
                 "holdout": {"false": miss, "n": len(xs)} if k["stat"] == "max" else None,
                 "value": k["value"], "tpl": {"trigger": k["trigger"], "text": k["text"]},
                 "evidence": [{"batch": b, "rounds": n} for b, n in ev.items()], "sources": sources(blk), "extracted_from": onto.version}
            a |= {f: render(k[f], a) for f in ("trigger", "text")}
            out.append({"id": f"DYN-{blk}-{kind}-{code}", "type": "StateJudgement", "name": f"{blk} {say}：{k['name']}", "attrs": a})
    return out


def set_bound(a: dict, v: float, user: str | None) -> None:
    """专家改界限：表达式与文字一起更新，保留原统计值。"""
    if not 0 < v < 1e5:
        raise ValueError("界限要填大于 0 的数")
    old, b = render(a["tpl"]["text"], a), a["bound"]
    stat = math.ceil(round(b["stat"]["max"] * 10, 6)) / 10 if b["source"] == STAT_TEXT["max"] or b.get("was") == STAT_TEXT["max"] else b["stat"]["p25"]
    was = b.get("was") or b["source"]
    b["value"] = v
    b["source"], b["was"], b["by"] = (was, None, None) if v == stat else ("专家确认值", was, user)
    a["trigger"] = render(a["tpl"]["trigger"], a)
    if a.get("text") == old:                                # 文字没手工改过才重写
        a["text"] = render(a["tpl"]["text"], a)
        if b["source"] == "专家确认值":
            a["text"] = a["text"].replace("已比参考轮里最长的一次还久", "超过专家确认的界限").replace("参考轮最迟", "专家确认最迟").replace("已超出参考轮的最大跌幅", "超出专家确认的界限")


def replay(onto: Ontology, rounds: list[dict], js: list) -> list[dict]:
    """逐秒回放历史轮：每条动态判断在参考轮与问题轮各提示了哪些轮。界限取自参考轮，参考轮不提示是必然的，看留一批次检验与问题轮。"""
    res = D.Resolver(onto)
    eng = Engine(onto)
    cots = {h: ks for h, ks in res.per_hearth("h.cot_avg").items()}
    tags = sorted({t for ks in cots.values() for t in ks})
    js = [j for j in js if "now.last" not in j.attrs["trigger"]]             # 看轮与轮之间的（稳定后等待）不在轮内回放
    every = cfg()["replay_every_s"]
    ec = D.offline_config()["extract"]
    out = {j.id: {"id": j.id, "reference": [], "n_reference": 0, "problem": [], "n_problem": 0} for j in js}
    blocks = {j.attrs["bind_to"] for j in js}
    wide: dict = {}
    for r in rounds:
        ref = r.get("usage") in ec["usage_for_experience"] and r["label"] not in ec["exclude_round_labels"]
        bad = r.get("usage") in ec["usage_for_risk"] or r["label"] in ec["exclude_round_labels"]
        if r["block"] not in blocks or not (ref or bad):
            continue
        if r["batch"] not in wide:
            wide = {r["batch"]: read_wide(r["batch"], tags)}
        w = wide[r["batch"]]
        st, en = pd.Timestamp(r["start_ts"]), pd.Timestamp(r["end_ts"])
        x = w.loc[st - pd.Timedelta(seconds=5):en]
        cot = {h: x[ks].mean(axis=1).to_numpy(dtype=float) for h, ks in cots.items()}
        ts = [(i - st).total_seconds() for i in x.index]
        sym: dict[int, list[str]] = defaultdict(list)
        for t, s in r["sym_t"]:
            sym[int(t)].append(s)
        tr = DY.Tracker(low_step=cfg()["low_step"])
        mine = [j for j in js if j.attrs["bind_to"] == r["block"] and j.attrs["practice"] == (r["sym_t"] or [(0, None)])[0][1]]
        fired: dict[str, float] = {}
        for i, t in enumerate(ts):
            now = tr.tick(t, r["round"] if t >= 0 else None, sym.get(int(t), []), {h: v[i] for h, v in cot.items()})
            if t >= 0 and int(t) % every == 0:
                for j in mine:
                    if j.id not in fired and DY._cond(eng, j.attrs["trigger"], {"now": now}):
                        fired[j.id] = t
        for j in mine:
            k = "reference" if ref else "problem"
            out[j.id][f"n_{k}"] += 1
            if j.id in fired:
                out[j.id][k].append({"batch": r["batch"], "round": r["round"], "at_s": round(fired[j.id])})
    return list(out.values())
