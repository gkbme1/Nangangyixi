"""效果对比：同一阶段、同样热值下，几种做法哪种效果更好。只作建议，不改推荐级别，也不改变在线排序。

1. 底线：COT 低于规程下限、停车、返工，有一项就不评为更优，分数再高也不行。
2. 标准：每项由专家定两个数，达到 good 得满分，到 bad 得 0 分，中间按比例。用固定标准，多一个批次不会改变别的做法的分数。
3. 权重：由专家定。权重小幅变化名次就反过来的，算接近，请专家判断。
没有填标准时只并排列出数值。以批次为单位：先取每个批次的数，再取各批次的中位数。标准存在 effect.local.yaml，保存后立即生效。
"""
from __future__ import annotations

import os
from collections import Counter, defaultdict
from datetime import datetime

import numpy as np
import pandas as pd
import yaml

from ..ontology.model import Ontology
from . import data as D
from . import experience as X
from . import scope as SC
from . import setup

FIELDS = ("good", "bad", "weight")
MAX = 1e5


def cfg() -> dict:
    return D.offline_config()["effect"]


# ------------------------------------------------------------------ 标准与权重
def file():
    return setup.file().with_name("effect.local.yaml")


def _num(v):
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < MAX else None


def _whole(x) -> bool:
    """三个数都有，且好坏方向对。"""
    return isinstance(x, dict) and None not in (v := [_num(x.get(k)) for k in FIELDS]) and v[0] < v[1] and v[2] > 0


def read() -> dict:
    """{阶段: {指标: {good, bad, weight}}}，另有 by、at。读不出来的当作没填。"""
    try:
        d = yaml.safe_load(file().read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        return {"value": {}}
    if not isinstance(d, dict) or not isinstance(d.get("value"), dict):
        return {"value": {}}
    val = {str(b): {k: {f: _num(x[f]) for f in FIELDS} for k, x in m.items() if k in cfg()["metrics"] and _whole(x)} for b, m in d["value"].items() if isinstance(m, dict)}
    return {"value": {b: m for b, m in val.items() if m}, "by": d.get("by") and str(d["by"]), "at": d.get("at") and str(d["at"])}


def save(value: dict, onto: Ontology, user: str) -> None:
    """一项的三个数要么都填，要么都不填。全部留空等于清除。"""
    ms, out = cfg()["metrics"], {}
    blocks = _blocks(onto)
    for b, m in value.items():
        if b not in blocks:
            raise ValueError(f"没有这个阶段：{b}")
        for k, x in m.items():
            if k not in ms:
                raise ValueError(f"没有这个指标：{k}")
            v = [x.get(f) for f in FIELDS]
            if all(y is None for y in v):
                continue
            name = ms[k]["label"]
            if None in v:
                raise ValueError(f"“{name}”的满分标准、0 分标准和权重要一起填；不评这一项就都留空")
            if None in map(_num, v):
                raise ValueError(f"“{name}”的数值不合理")
            if v[0] >= v[1]:
                raise ValueError(f"“{name}”越小越好，满分标准要小于 0 分标准")
            if v[2] <= 0:
                raise ValueError(f"“{name}”的权重要大于 0；不评这一项就都留空")
            out.setdefault(b, {})[k] = dict(zip(FIELDS, map(float, v)))
    p = file()
    if not out:
        p.unlink(missing_ok=True)
        return
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(yaml.safe_dump({"value": out, "by": user, "at": datetime.now().isoformat(timespec="minutes")}, allow_unicode=True, sort_keys=False), encoding="utf-8")
    os.replace(tmp, p)


def _blocks(onto: Ontology) -> list[str]:
    return [o.attrs.get("code") or o.id.split(":")[1] for o in onto.by_type("LoopBlock")]


def standards(onto: Ontology, rounds: list[dict]) -> dict:
    """标准页：指标、已填的数、每个阶段参考批次的历史范围（供填的时候参考）。"""
    out = {}
    for b in _blocks(onto):
        rows = list(batches(onto, rounds, b).values())
        out[b] = {k: [min(v), max(v)] if (v := [r["values"][k] for r in rows if r["values"][k] is not None]) else None for k in cfg()["metrics"]}
    return {"metrics": metrics(), "blocks": _blocks(onto), "ranges": out, **read()}


def metrics() -> list[dict]:
    return [{"id": k, **{f: m[f] for f in ("label", "what", "unit")}} for k, m in cfg()["metrics"].items()]


# ------------------------------------------------------------------ 每个批次的数值与底线
def floor(onto: Ontology, block: str) -> dict | None:
    """本阶段适用的 COT 规程下限，取自本体；这个阶段没有规定时返回 None。"""
    cid, side = cfg()["floor"]
    c = onto.get(cid)
    if c is None or f"SFC:{block}" not in onto.out(cid, "bound_to"):
        return None
    lim = (c.attrs.get("limit_by_furnace") or {}).get(onto.meta.get("main_furnace"), c.attrs["limit"])
    return {"id": cid, "name": c.name, "value": lim[side == "high"] if isinstance(lim, list) else lim}


def batches(onto: Ontology, rounds: list[dict], block: str) -> dict[str, dict]:
    """参考批次在本阶段的全部轮（含标为调整过量的，不挑好的算）。"""
    use, lim = set(D.offline_config()["extract"]["usage_for_experience"]), floor(onto, block)
    last = {}
    for r in rounds:
        if r["batch"] not in last or r["start_ts"] > last[r["batch"]]["start_ts"]:
            last[r["batch"]] = r
    out = {}
    for b in dict.fromkeys(r["batch"] for r in rounds if r["block"] == block and r.get("usage") in use):
        rs = [r for r in rounds if r["block"] == block and r["batch"] == b]
        med = lambda k: None if not (v := [r[k] for r in rs if r.get(k) is not None]) else float(np.median(v))
        low = min((r["cot_min"] for r in rs if r["cot_min"] is not None), default=None)
        back = sum("FEED_DOWN" in r["skeleton"] for r in rs)
        broke = []
        if lim and low is not None and low < lim["value"]:
            broke.append(f"COT 最低 {low:g} ℃，低于规程下限 {lim['value']:g} ℃")
        if rs[0]["result"] == "trip" and last[b]["block"] == block:
            broke.append("停车")
        if back:
            broke.append(f"返工 {back} 轮")
        span = (max(pd.Timestamp(r["end_ts"]) for r in rs) - min(pd.Timestamp(r["start_ts"]) for r in rs)).total_seconds() / 60
        val = {"cot_drop": med("cot_drop_max"), "stage_min": span, "settle": med("settle_min"), "ops": float(np.mean([r["n_ops"] for r in rs]))}
        out[b] = {"batch": b, "rounds": len(rs), "broke": broke, "values": {k: None if val[k] is None else round(val[k], 1) for k in cfg()["metrics"]}}
    return out


# ------------------------------------------------------------------ 分做法
def practices(rounds: list[dict], block: str, info: dict[str, dict]) -> dict[str, list[dict]]:
    """{热值: [做法]}。做法 = 动作顺序 + 幅度（大步 / 小步，与提取时分法相同）。一个批次按它用得多的顺序只算一种。"""
    pool: dict[tuple, list[dict]] = defaultdict(list)
    for b in info:
        rs = [r for r in rounds if r["block"] == block and r["batch"] == b and r["core"]]
        if rs:
            core = Counter(tuple(r["core"]) for r in rs).most_common(1)[0][0]
            pool[rs[0]["hv_level"], core] += [r for r in rs if tuple(r["core"]) == core]
    out: dict[str, list[dict]] = defaultdict(list)
    for (hv, core), rs in pool.items():
        k = X.amount_key(rs)
        for part in X.amount_groups(rs):
            amt = X.amounts(part, k)
            for ids in _apart(sorted({r["batch"] for r in part}), amt, info):
                out[hv].append({"core": list(core), "param": k, "batches": ids, "amounts": [round(amt[b], 1) for b in ids if b in amt]})
    return out


def _apart(ids: list[str], amt: dict[str, float], info: dict[str, dict]) -> list[list[str]]:
    """碰到底线的批次幅度都比其余的大（或都小）时单独列，免得连累另一种幅度；分不开就不拆，整组不评。"""
    bad = [b for b in ids if info[b]["broke"]]
    ok = [b for b in ids if b not in bad]
    if not bad or not ok or any(b not in amt for b in ids):
        return [ids]
    lo, hi = [amt[b] for b in ok], [amt[b] for b in bad]
    return [ok, bad] if max(lo) < min(hi) or max(hi) < min(lo) else [ids]


# ------------------------------------------------------------------ 打分
def score(v: float, s: dict) -> float:
    return round(min(1.0, max(0.0, (s["bad"] - v) / (s["bad"] - s["good"]))) * 100, 1)


def _lead(a: dict, b: dict, std: dict) -> bool:
    """每项权重各自增减 close 之内，a 是否始终领先 b。"""
    d = [std[k]["weight"] * (a["scores"][k] - b["scores"][k]) for k in std]
    return sum(d) - cfg()["close"] * sum(map(abs, d)) > 1e-9


def compare(onto: Ontology, items: list[dict], rounds: list[dict], block: str) -> dict:
    info, std, need = batches(onto, rounds, block), read()["value"].get(block, {}), D.offline_config()["extract"]["min_batches"]
    unit = D.offline_config()["extract"]["params"]
    label = {k: m["label"] for k, m in cfg()["metrics"].items()}
    groups = []
    for hv, ps in sorted(practices(rounds, block, info).items(), key=lambda x: -sum(len(p["batches"]) for p in x[1])):
        for p in ps:
            rows = [info[b] for b in p["batches"]]
            p["name"] = "→".join(SC.say(s) for s in p["core"])
            p["amount"] = X.span(p["amounts"], unit[p["param"]]) if p["amounts"] else ""
            p["rows"], p["broke"] = rows, [{"batch": r["batch"], "why": r["broke"]} for r in rows if r["broke"]]
            p["values"], p["spread"] = {}, {}
            for k in label:
                v = [r["values"][k] for r in rows if r["values"][k] is not None]
                p["values"][k], p["spread"][k] = (round(float(np.median(v)), 1), [min(v), max(v)]) if v else (None, None)
            p["items"] = [i["id"] for i in items if i["type"] == "Experience" and i["status"] not in ("rejected", "withdrawn") and i["attrs"]["bind_to"] == block
                          and i["attrs"].get("skeleton", [])[:len(p["core"])] == p["core"] and {hv, "不分"} & set((i["attrs"].get("hv_level") or "").split("，")[0].split("/"))
                          and {e["batch"] for e in i["attrs"].get("evidence", [])} & set(p["batches"])]
            p["state"] = "broke" if p["broke"] else "few" if len(p["batches"]) < need else "plain" if not std else "lack" if any(p["values"][k] is None for k in std) else "ok"
            p["scores"] = {k: score(p["values"][k], s) for k, s in std.items()} if p["state"] == "ok" else {}
            tot = sum(s["weight"] for s in std.values())
            p["total"] = round(sum(p["scores"][k] * s["weight"] for k, s in std.items()) / tot, 1) if p["state"] == "ok" else None
        order = {"ok": 0, "plain": 1, "lack": 2, "few": 3, "broke": 4}
        ps.sort(key=lambda p: (order[p["state"]], -(p["total"] or 0), -len(p["batches"])))
        groups.append({"hv": hv, "practices": ps, **_verdict(ps, std, label, need)})
    return {"block": block, "metrics": metrics(), "standard": std, "floor": floor(onto, block), "min_batches": need, "close": cfg()["close"], "groups": groups}


def _verdict(ps: list[dict], std: dict, label: dict, need: int) -> dict:
    full = lambda p: p["name"] + (f"（{p['amount']}）" if p["amount"] else "")
    ok = [p for p in ps if p["state"] == "ok"]
    if not std:
        return {"verdict": "plain", "text": "这个阶段还没有填标准和权重，只并排列出数值，不下结论。"}
    if len(ok) < 2:
        return {"verdict": "few", "text": f"没碰到底线、又至少有 {need} 个批次的做法不足两种，不能比较优劣。"}
    a = ok[0]
    near = [p for p in ok[1:] if not _lead(a, p, std)]
    if near:
        for p in [a, *near]:
            p["mark"] = "near"
        return {"verdict": "near", "text": f"“{full(a)}”与{'、'.join(f'“{full(p)}”' for p in near)}接近，权重稍有变化名次就可能反过来，请专家判断。"}
    a["mark"], b = "best", ok[1]
    win = [label[k] for k in std if a["scores"][k] > b["scores"][k]]
    lose = [label[k] for k in std if a["scores"][k] < b["scores"][k]]
    return {"verdict": "best", "text": f"按现在的标准和权重，“{full(a)}”效果更优。与第二名相比，{'、'.join(win)}更好" + (f"，{'、'.join(lose)}较差" if lose else "") + "。"}
