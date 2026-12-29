"""经验的证据评估（不改变建议取值，只说明它有多可信、哪些还不知道）。

- 条件分三类：必要条件决定是否适用；辅助条件（证据覆盖的工况 + 专家补充）只影响匹配程度；
  历史里没变化过、看不出作用的列为未知，待专家确认。
- 动态响应与操作结果由证据轮统计；数值来源标明单批次实测 / 历史中位数 / 统计范围 / 专家确认值。
- 做法冲突、各批次差别大、样本少都写进可信程度与待确认问题。
"""
from __future__ import annotations

import sqlite3
from datetime import datetime

import numpy as np

from ..ontology.model import Ontology
from . import data as D
from . import experience as X
from . import situation as SI


def cfg() -> dict:
    return D.offline_config()["evidence"]


def stats(vals, unit=None) -> dict | None:
    v = [float(x) for x in vals if x is not None and x == x]
    if not v:
        return None
    r = lambda x: round(float(x), 3)
    return {"min": r(min(v)), "p25": r(np.percentile(v, 25)), "median": r(np.median(v)), "p75": r(np.percentile(v, 75)),
            "max": r(max(v)), "n": len(v), "unit": unit}


def reference(rounds: list[dict]) -> list[dict]:
    ec = D.offline_config()["extract"]
    return [r for r in rounds if r.get("usage") in ec["usage_for_experience"] and r["label"] not in ec["exclude_round_labels"] and r["skeleton"]]


def of_item(item: dict, rounds: list[dict]) -> list[dict]:
    """这条经验的证据轮。"""
    want = {(e["batch"], n) for e in item["attrs"].get("evidence", []) for n in e["rounds"]}
    return [r for r in rounds if r["block"] == item["attrs"].get("bind_to") and (r["batch"], r["no"]) in want]


def response(rs: list[dict]) -> dict:
    out = {k: {**s, "label": q["label"]} for k, q in cfg()["show"].items() if (s := stats([r.get(k) for r in rs], q["unit"]))}
    d = [r["cot_dir"] for r in rs if r.get("cot_dir")]
    return {"stats": out, "cot_dir": {x: d.count(x) for x in dict.fromkeys(d)}, "n": len(rs)}


def result(onto: Ontology, rs: list[dict]) -> dict:
    """操作结果。操作员当时的预期没有记录，“是否达到预期”不能从历史判断。"""
    lim = {}
    for r in rs:
        if r["block"] not in lim:
            c = onto.get("PROC-COT")
            on = c is not None and r["block"] in {onto[s].attrs.get("code") for s in onto.out(c.id, "bound_to")}
            lim[r["block"]] = c.attrs["limit"][0] if on else None
    low = [r for r in rs if lim[r["block"]] is not None and r["cot_min"] is not None and r["cot_min"] < lim[r["block"]]]
    return {"rounds": len(rs), "steady": sum(r["result"] != "trip" or not r["last_in_block"] for r in rs),
            "next_round": sum(not r["last_in_block"] for r in rs), "cot_low": len(low),
            "abnormal": sum(r.get("usage") == "abnormal" or r["label"] in ("over", "under") for r in rs)}


_need: dict = {}


def necessary(onto: Ontology, item: dict, ref: list[dict], key) -> list[dict]:
    """必要条件逐条说明依据：参考轮里一直满足的条件，历史看不出它是否必要。"""
    a = item["attrs"]
    t = SI.tree(a.get("conditions") or a.get("trigger"))
    ob = onto.get(f"SFC:{a['bind_to']}")
    rng = (ob.attrs.get("range") if ob else None) or {}
    ref = [r for r in ref if r["block"] == a["bind_to"]]
    out = []
    for x in SI.leaves(t):
        if SI.quantities()[x["q"]].get("risk"):
            continue
        d = {"q": x["q"], "text": SI.leaf_text(x)}
        if x["q"] == "load_pct" and x["op"] == "between" and x["value"] == [rng.get("load_min", 0), rng.get("load_max")]:
            out.append({**d, "basis": "规程的步序负荷范围", "ok": True})
            continue
        k = (key, onto.version, a["bind_to"], SI.leaf_expr(x))
        if k not in _need:
            if len(_need) > 500:
                _need.clear()
            h = SI.trial(onto, ref, {"join": "and", "items": [x]})["rounds"]
            _need[k] = (sum(i["hit"] for i in h), len(h))
        n, m = _need[k]
        always = m > 0 and n == m
        out.append({**d, "hit": n, "of": m, "ok": not always, "basis": (
            f"本阶段 {m} 个参考轮全部满足，看不出是否必要" if always else f"本阶段参考轮 {n}/{m} 满足"
            + ("；燃料跟进参数按热值分别统计" if x["q"] == "hv_level" else ""))})
    return out


def conflicts(item: dict, items: list[dict]) -> list[dict]:
    """同一阶段、同样热值下做法或幅度不一致的其他经验。"""
    if item["type"] != "Experience":
        return []
    c, a = cfg(), item["attrs"]
    say = D.offline_config()["extract"]["symbol_text"]
    hv = set((a.get("scope") or {}).get("hv_level", {}))
    fs = lambda x: (x["attrs"].get("params", {}).get("feed_step") or {}).get("median")
    out = []
    for o in items:
        b = o["attrs"]
        if o["type"] != "Experience" or o["id"] == item["id"] or o["status"] in ("rejected", "withdrawn") or b["bind_to"] != a["bind_to"]:
            continue
        both = hv & set((b.get("scope") or {}).get("hv_level", {}))
        if not both or not a.get("skeleton") or not b.get("skeleton"):
            continue
        nb = len(b.get("evidence", []))
        if a["skeleton"][0] != b["skeleton"][0]:
            out.append({"id": o["id"], "key": f"conflict:{b['skeleton'][0]}", "text":
                        f"热值{'/'.join(sorted(both))}时另有“{'→'.join(say.get(s, s) for s in b['skeleton'][:2])}”的做法（{o['id']}，{nb} 个批次），先后顺序相反"})
        elif fs(item) and fs(o) and abs(fs(item) - fs(o)) / max(fs(item), fs(o)) > c["conflict_diff"]:
            out.append({"id": o["id"], "key": f"amount:{o['id']}", "text": f"同一做法的 {o['id']} 每轮提量 {fs(o):g} t/h，本条 {fs(item):g} t/h，幅度不一致"})
    seen: set = set()
    return [x for x in out if not (x["key"] in seen or seen.add(x["key"]))]


def assess(onto: Ontology, item: dict, rounds: list[dict], items: list[dict], key=None, ops: list | None = None) -> dict:
    from . import differ as DF
    if item["type"] == "OpExperience":
        from . import ops as OP
        return OP.assess(onto, item, ops or [], rounds, key)
    c, a = cfg(), item["attrs"]
    rs, answers = of_item(item, rounds), a.get("answers") or {}
    nb, nr = len({r["batch"] for r in rs}), len(rs)
    need = necessary(onto, item, reference(rounds), key) if item["type"] == "Experience" else []
    con = conflicts(item, items)
    diffs = DF.analyse(onto, item, rounds, key)
    by = {d["kind"]: d for d in diffs}
    q: list[dict] = []
    ask = lambda k, text: q.append({"key": k, "text": text, "answer": answers.get(k)})
    # 做法冲突、差别大
    for x in con:
        ask(x["key"], x["text"] + "。" + (by[DF.ORDER]["text"] if DF.ORDER in by and x["key"].startswith("conflict:") else "同样工况下优先用哪一种？"))
    spread = []
    if d := by.get(DF.AMOUNT):
        spread.append(d["title"].removesuffix("各批次差别大"))
        ask(f"spread:{d['param']}", f"{d['title']}：" + "，".join(f"{len(g['batches'])} 个批次 {g['name']}" for g in d["groups"]) + f"。{d['text']}")
    for p in c["spread_params"] if item["type"] == "Experience" else []:
        if any(p == d["param"] for d in diffs if d["kind"] == DF.AMOUNT):
            continue
        s = (a.get("params") or {}).get(p)
        s = (s or {}).get("stat") or s
        if s and s.get("median") and None not in (s.get("p25"), s.get("p75")) and (s["p75"] - s["p25"]) / abs(s["median"]) > c["spread_max"]:
            name = {"feed_step": "每轮提量", "fuel_ratio": "燃料跟进比例"}[p]
            spread.append(name)
            ask(f"spread:{p}", f"{name}各批次差别大（常见 {s['p25']:g}～{s['p75']:g}），什么情况下用大步、什么情况下用小步？历史数据里没有找到原因")
    for x in need:
        if not x["ok"]:
            ask(f"need:{x['q']}", f"“{x['text']}”在参考轮里一直满足，不满足时能不能用？是否真的是必要条件？")
    # 辅助条件：证据覆盖的工况；只出现过一种取值的，换一种是否适用没有数据
    aux = []
    for k, label in c["dims"].items():
        cnt: dict[str, set] = {}
        for r in rs:
            if r.get(k) is not None:
                cnt.setdefault(str(r[k]), set()).add(r["batch"])
        if not cnt:
            continue
        aux.append({"key": k, "label": label, "seen": {v: len(b) for v, b in sorted(cnt.items())}})
        vals = (SI.quantities().get(k) or {}).get("values") or []
        gone = [v for v in vals if v not in cnt]
        said = [x["value"] for x in SI.leaves(SI.tree(a.get("conditions"))) if x["q"] == k and x["op"] == "eq"]
        if bare := [v for v in said if v not in cnt]:
            ask(f"dim:{k}", f"条件里包含“{label}{'、'.join(bare)}”，但没有这种工况的证据，参数借用了“{'、'.join(cnt)}”的统计，是否适用？")
        elif gone and not said and item["type"] != "RiskPattern":
            ask(f"dim:{k}", f"{label}只有“{'、'.join(cnt)}”的证据，“{'、'.join(gone)}”时是否适用？")
    b = a.get("bound") or {}
    if b.get("source") == "历史最大值" and b["stat"]["max"] > c["outlier"] * b["stat"]["p75"]:
        ask("outlier", f"界限 {b['value']:g} {b['unit']} 来自个别轮，多数轮不超过 {b['stat']['p75']:g} {b['unit']}，按这个界限提示会偏晚，是否改小？")
    ranges = {}
    for k, x in c["ranges"].items():
        s = stats([r.get(k) for r in rs], x["unit"])
        if s:
            ranges[k] = {**s, "label": x["label"]}
            if item["type"] != "RiskPattern":
                ask(f"range:{k}", f"{x['label']}只在 {s['min']:g}～{s['max']:g} {x['unit']} 之间有证据，更低或更高时是否适用？")
    # 可信程度
    names = list(c["credibility"])
    lv = next((i for i, n in enumerate(names) if nb >= c["credibility"][n]["batches"] and nr >= c["credibility"][n]["rounds"]), len(names))
    why = [f"{nb} 个批次 {nr} 轮"]
    if spread:
        lv, why = lv + 1, [*why, f"{'、'.join(spread)}差别大"]
    if any(not answers.get(x["key"]) for x in con):
        lv, why = lv + 1, [*why, "存在未确认的做法冲突"]
    names.append("低")
    if nb == 1:
        why.append("只有单个批次，不能当作普遍规律")
    return {"batches": nb, "rounds": nr, "credibility": names[min(lv, len(names) - 1)], "why": why, "conflicts": con, "diffs": diffs, "necessary": need,
            "auxiliary": aux, "ranges": ranges, "questions": q, "open": sum(not x["answer"] for x in q),
            "response": response(rs), "result": result(onto, rs) if rs else None}


def answer(con: sqlite3.Connection, oid: str, key: str, text: str, user: str) -> dict:
    """专家对待确认问题的意见，记录填写人与时间；空文字表示撤回。只写在经验库，不改已发布版本。"""
    def put(d):
        ans = dict(d["attrs"].get("answers") or {})
        if text.strip():
            ans[key] = {"text": text.strip()[:500], "by": user, "ts": datetime.now().isoformat(timespec="seconds")}
        else:
            ans.pop(key, None)
        d["attrs"]["answers"] = ans
    return X.patch(con, oid, put)
