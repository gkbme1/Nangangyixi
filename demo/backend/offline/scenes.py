"""工况场景：场景定义（config/scenes.yaml）→ 历史样本数 → 对应的经验与待确认事项。"""
from __future__ import annotations

from collections import defaultdict
from functools import lru_cache

from ..engine.expr import Engine
from ..ontology.model import Ontology
from . import data as D
from . import evidence as E


@lru_cache(maxsize=1)
def cfg() -> dict:
    return D._load(D.UI_CFG.parent / "scenes.yaml")


def _ctx(r: dict, warn: dict) -> dict:
    return {**warn, "load_pct": r["load_start"] or 0.0, "hv_level": r["hv_level"], "round_index": r["no"],
            **{k: r.get(k) for k in ("feed_type", "charge_type", "other_furnace")},
            "first": r["sym_t"][0][1] if r["sym_t"] else None,
            **{k: r.get(v) if r.get(v) is not None else float("nan") for k, v in
               (("feed_p", "feed_p_start"), ("fg_p", "fg_p_start"), ("cot", "cot_start"), ("cot_swing", "cot_swing_pre"))}}


def _warn(onto: Ontology) -> dict:
    out = {}
    for k, cid in cfg()["warn"].items():
        c = onto.get(cid)
        y = ((c.attrs.get("warn") or {}).get("yellow") if c else None)
        out[k] = c.attrs["limit"] + y if y is not None else float("nan")
    return out


def overview(onto: Ontology, rounds: list[dict], items: list[dict], assess: dict[str, dict]) -> dict:
    c, eng, warn = cfg(), Engine(onto), _warn(onto)
    ref = E.reference(rounds)
    bad = [r for r in rounds if r.get("usage") == "abnormal" or r["label"] in ("over", "under")]
    live = [i for i in items if i["status"] not in ("rejected", "withdrawn")]
    ids = {i["id"]: {(i["attrs"]["bind_to"], e["batch"], n) for e in i["attrs"].get("evidence", []) for n in e["rounds"]} for i in live}
    out = []
    for s in c["scenes"]:
        e = s.get("when")
        known = bool(e or s.get("blocks"))
        fit = lambda r: known and (not s.get("blocks") or r["block"] in s["blocks"]) and (not e or bool(eng.eval(e, extra=_ctx(r, warn))))
        rs, ps = [r for r in ref if fit(r)], [r for r in bad if fit(r)]
        nb = len({r["batch"] for r in rs})
        keys = {(r["block"], r["batch"], r["no"]) for r in rs + ps}
        link = []
        for i in live:
            if s.get("kinds") is not None:
                if i["type"] != "StateJudgement" or i["attrs"]["kind"] not in s["kinds"]:
                    continue
            elif i["type"] == "StateJudgement" and s["cat"] != "load":
                continue
            n = len(ids[i["id"]] & keys)
            if n:
                link.append({"id": i["id"], "type": i["type"], "status": i["status"], "n": n, "of": len(ids[i["id"]]),
                             "credibility": assess.get(i["id"], {}).get("credibility")})
        by: dict[str, int] = defaultdict(int)
        for r in rs:
            by[r["batch"]] += 1
        out.append({**{k: s.get(k) for k in ("id", "cat", "name", "definition", "basis", "blocks", "kinds")}, "when": e, "pending": s.get("pending", []),
                    "batches": nb, "rounds": len(rs), "problem_rounds": len(ps), "by_batch": dict(by),
                    "state": "定不出判据" if not known else "数据不足" if not nb else "样本少" if nb < c["min_batches"] else "有样本", "items": link})
    combo: dict[tuple, dict] = {}                     # 历史中实际出现过的工况组合（不列没出现过的）
    dims = E.cfg()["dims"]
    for r in ref:
        k = tuple(str(r.get(d) or "—") for d in dims)
        x = combo.setdefault(k, {"batches": set(), "rounds": 0})
        x["batches"].add(r["batch"])
        x["rounds"] += 1
    rg = {k: {**s, "label": x["label"]} for k, x in E.cfg()["ranges"].items() if (s := E.stats([r.get(k) for r in ref], x["unit"]))}
    sw = E.stats([r.get("cot_swing_pre") for r in ref], "℃")
    if sw:
        rg["cot_swing_pre"] = {**sw, "label": "轮前 5 分钟 COT 波动"}
    qs: dict[str, dict] = {}                          # 各经验里还没有答复的问题，相同的合并
    for i in live:
        for q in assess.get(i["id"], {}).get("questions", []):
            if not q["answer"] and i["type"] == "Experience":
                qs.setdefault(q["text"], {"text": q["text"], "items": []})["items"].append(i["id"])
    ec = D.offline_config()["extract"]
    return {"note": c.get("note"), "categories": c["categories"], "scenes": out, "dims": list(dims.values()),
            "combos": [{"values": list(k), "batches": len(x["batches"]), "rounds": x["rounds"]} for k, x in sorted(combo.items(), key=lambda i: -len(i[1]["batches"]))],
            "ranges": rg, "pending": c["pending"], "questions": list(qs.values()), "fields": c["fields"], "sources": c["sources"],
            "credibility": E.cfg()["credibility"], "min_batches": ec["min_batches"], "min_rounds": ec["min_rounds"],
            "counts": {"cases": sum(i["type"] == "Case" for i in live), "experiences": sum(i["type"] == "Experience" for i in live),
                       "judgements": sum(i["type"] == "StateJudgement" for i in live), "risks": sum(i["type"] == "RiskPattern" for i in live),
                       "ops": sum(i["type"] == "OpExperience" and i["status"] != "fact" for i in live), "facts": sum(i["status"] == "fact" for i in live),
                       "batches": len({r["batch"] for r in ref}), "rounds": len(ref)}}
