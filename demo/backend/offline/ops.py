"""阶段级、事件级操作经验（OpExperience，编号 OP-…）：条目、证据评估、回放检验，以及全部经验统一的 11 项输出。

有稳定触发条件的事件级操作、以及阶段级操作 → 草稿，由专家确认后发布；
找不到触发条件的事件级操作 → 历史操作事实（fact），不能确认，不进版本。专家给出条件后才成为草稿。
"""
from __future__ import annotations

from collections import Counter, defaultdict

import numpy as np
import pandas as pd

from ..engine import advice
from ..engine.expr import Engine
from ..ontology.model import Ontology
from . import data as D
from . import evidence as E
from . import scope as SC
from . import situation as SI

TYPE = "OpExperience"
STABLE, GIVEN, IN_STAGE = "稳定条件", "专家给定", "进入该阶段"
SOURCE = "历史批次统计"


def place(stages: list[str]) -> str:
    """循环块 A/B、步序 18（页面再换成步序名）。"""
    loop = [s for s in stages if s in "ABCD"]
    return "、".join((["循环块 " + "/".join(loop)] if loop else []) + [f"步序 {s}" for s in stages if s not in loop])


def _g(x) -> str:
    return f"{x:.4g}"


def _span(s: dict | None, unit: str = "") -> str:
    return "—" if not s else f"{_g(s['p25'])} {unit}".strip() if s["p25"] == s["p75"] else f"{_g(s['p25'])}～{_g(s['p75'])} {unit}".strip()


def _times(s: dict) -> str:
    """次数都是整数，直接写最小～最大。"""
    return f"{s['min']:g} 次" if s["min"] == s["max"] else f"{s['min']:g}～{s['max']:g} 次"


def action_text(a: dict) -> str:
    x = a["action"]
    d, to, u = x.get("delta"), x.get("to"), x.get("unit") or ""
    if not u or not d:
        return SC.say(a["symbol"])
    if to and to["min"] == to["max"]:
        return f"{SC.say(a['symbol'])}，调到 {_g(to['median'])} {u}"
    m = f"{'+' if d['median'] > 0 else '−'}{_g(abs(d['median']))} {u}"
    return f"{SC.say(a['symbol'])}，每次 {m}" + ("" if d["p25"] == d["p75"] else f"（常见 {_span(d)}）")


def _tree(row: dict) -> dict | None:
    f = (row.get("trigger") or {}).get("found")
    if not f:
        return None
    q = D.offline_config()["situation"]["quantities"].get(f["var"])
    if not q:                                             # 变量清单里另写的表达式，页面的条件组表示不了
        return None
    leaf = {"q": f["var"], "op": f["side"], "value": f["value"], **({"scope": "any"} if q.get("per") == "hearth" else {})}
    return SI.clean({"join": "and", "items": [leaf]})


def trigger_text(a: dict) -> str:
    t = SI.tree(a.get("trigger")) if a.get("trigger") else None
    return SI.text(t) if t else a.get("trigger") or ""


def text_of(a: dict) -> str:
    w, n = a["where"], a["count"]
    pre = f"{place(a['stages'])}："
    act, freq = action_text(a), f"{a['batches']} 个批次共 {a['times']} 次"
    cond = trigger_text(a)
    if a["op_scope"] == SC.STAGE:
        return pre + (f"{cond}时，" if cond else "") + f"{act}。每批次 {_times(n)}，进入本步后 {_span(w['into_s'], 's')} 开始；{freq}。不属于每轮的操作。"
    if not cond:
        return pre + f"历史上做过{act}，{freq}。没有找到稳定的触发条件，只作为历史操作事实，不能当作规则。"
    return pre + f"{cond}时，{act}。不固定在第几轮，每批次 {_times(n)}；{freq}。"


def items(onto: Ontology, rows: list[dict], sources) -> list[dict]:
    units, need = SC.cfg().get("units") or {}, D.offline_config()["extract"]["min_batches"]
    out = []
    for r in rows:
        if r["scope"] == SC.ROUND:
            continue
        gs, loop = r["ops"], r["key"].endswith(":loop")
        tr = r.get("trigger") or {}
        f, tree = tr.get("found"), _tree(r)
        expr = SI.expr(tree) if tree else (f"{SC.variables()[f['var']]['expr']} {SI.OPS[f['side']][0]} {f['value']:g}" if f else None)
        ev = defaultdict(list)
        for g in gs:
            ev[g["batch"]].append({"code": g["round"] or g["stage"], "ts": str(g["ts"])})
        inr = sum(g["round"] is not None for g in gs)
        rn = [int(g["round"].split("#")[1]) for g in gs if g["round"]]
        a = {"bind_to": r["stages"][0], "stages": r["stages"], "symbol": r["symbol"], "op_key": r["key"], "op_scope": r["scope"], "op_scope_by": r["scope_by"],
             "scope_why": r["why"], "acts_on": [k["loop_kind"] for k in onto.meta["symbols"] if k["symbol"] == r["symbol"]][:1],
             "action": {"unit": units.get(r["symbol"]), "delta": SC._q([float(np.median(g["by"])) for g in gs if g["by"]]), "to": SC._q([g["to"] for g in gs if "to" in g])},
             "trigger": expr, "trigger_state": STABLE if f else IN_STAGE if r["scope"] == SC.STAGE else SC.PENDING, "trigger_why": tr.get("why"),
             "found": f, "times": r["times"], "batches": r["batches"], "of_batches": r["of_batches"], "count": r["per_batch"],
             "where": {"stages": dict(Counter(g["stage"] for g in gs)), "in_round": inr, "between": len(gs) - inr if loop else None,
                       "round_no": SC._q(rn, 0), "load": SC._q([x["load_pct"][0] for x in r["did"]], 1), "into_s": SC._q([g["into_s"] for g in gs], 0),
                       "after_main_s": SC._q([g["after_main_s"] for g in gs if g["after_main_s"] is not None], 0)},
             "evidence": [{"batch": b, "rounds": [], "at": x} for b, x in sorted(ev.items())],
             "sources": sources(r["stages"][0]), "extracted_from": onto.version}
        a["text"] = text_of(a)
        ok = r["batches"] >= need and (r["scope"] == SC.STAGE or expr)
        out.append({"id": f"OP-{r['symbol']}" if loop else f"OP-{r['stages'][0]}-{r['symbol']}", "type": TYPE,
                    "name": f"{r['name']}（{r['scope']}）", "attrs": a, "status": "draft" if ok else "fact"})
    return out


def retrigger(d: dict, expr: str | None, user: str | None) -> str:
    """专家改触发条件：文字没手工改过时一并重写。返回新状态。"""
    a = d["attrs"]
    old = text_of(a)
    a["trigger"], a["trigger_by"] = expr or None, user
    a["trigger_state"] = GIVEN if expr else IN_STAGE if a["op_scope"] == SC.STAGE else SC.PENDING
    if a.get("text") == old:
        a["text"] = text_of(a)
    return "draft" if a["batches"] >= D.offline_config()["extract"]["min_batches"] and (expr or a["op_scope"] == SC.STAGE) else "fact"


def confirm_problem(d: dict, need: int) -> str | None:
    a = d["attrs"]
    if a["batches"] < need:
        return f"只有 {a['batches']} 个批次做过，至少要 {need} 个批次才能确认为经验"
    if a["op_scope"] == SC.EVENT and not a.get("trigger"):
        return "没有触发条件，只能作为历史操作事实。先核对并填写触发条件，再确认"
    return None


# ------------------------------------------------------------------ 证据评估
_hit: dict = {}


def _fits(onto, a, row, first, key) -> dict | None:
    """当前的触发条件放回历史：做的时候是否成立，没做的时候是否不成立。"""
    if not a.get("trigger") or a["op_scope"] != SC.EVENT:
        return None
    k = (key, onto.version, a["op_key"], a["trigger"])
    if key is None or k not in _hit:
        eng = Engine(onto)
        pr = SI.Primer(eng, [a["trigger"]])
        out = {}
        for name, pts in (("did", row["did"]), ("not", row["not"])):
            out[name] = [(x["batch"], _true(eng, pr, first, x, a["trigger"])) for x in pts]
        if len(_hit) > 200:
            _hit.clear()
        _hit[k] = out
    h = _hit[k]
    by = {b: [sum(v for x, v in h["did"] if x == b), sum(x == b for x, _ in h["did"]), sum(v for x, v in h["not"] if x == b), sum(x == b for x, _ in h["not"])]
          for b in sorted({x for x, _ in h["did"] + h["not"]})}
    t = np.array(list(by.values())).sum(axis=0).tolist() if by else [0] * 4
    return {"did_ok": t[0], "did": t[1], "not_hit": t[2], "not": t[3], "by_batch": by}


def _true(eng, pr, first, x, expr) -> bool:
    p = {**first[x["batch"]], "block": x["stage"], "no": x["round_index"][0] if x["round_index"] else None, "start_ts": x["ts"], "load_start": x["load_pct"][0]}
    pr.at(p)
    return advice._cond(eng, expr, SI.context(p))


def assess(onto: Ontology, item: dict, rows: list[dict], rounds: list[dict], key=None) -> dict:
    c, a = E.cfg(), item["attrs"]
    ans = a.get("answers") or {}
    row = next((r for r in rows if r["key"] == a["op_key"]), None)
    first = {}
    for r in rounds:
        first.setdefault(r["batch"], r)
    mine = [e["batch"] for e in a["evidence"]]
    q: list[dict] = []
    ask = lambda k, text: q.append({"key": k, "text": text, "answer": ans.get(k)})
    say, f, lost = SC.say(a["symbol"]), a.get("found"), "、".join(SC.cfg().get("unrecorded", []))
    split = f and len(f["groups"]) > 1
    if split:
        g = f["groups"]
        ask("bounds", f"各批次做“{say}”的界限不一致：" + "；".join(f"{len(x['batches'])} 个批次约 {_g(x['value'])} {f['unit'] or ''}（{'、'.join(x['batches'])}）" for x in g) +
            f"。{_explain(first, g, c['dims'])}按哪个界限提示？")
    if a["op_scope"] == SC.EVENT:
        if a["trigger_state"] == SC.PENDING:
            ask("cause", f"{a.get('trigger_why') or '没有找到稳定的触发条件'}。当时是依据什么做的？{lost}没有记录，需要专家补充")
        elif f and a["trigger_state"] == STABLE:
            ask("cause", f"“{f['label']}”是统计上对得上的条件，不能证明就是操作原因。做“{say}”时是否确实看它？")
    else:
        ask("cause", f"历史上都在这一步做，但为什么在这个时刻做没有记录。是规程要求，还是要先看到某个参数？")
        if a["count"]["p25"] != a["count"]["p75"]:
            ask("count", f"每批次做 {_g(a['count']['min'])}～{_g(a['count']['max'])} 次，次数由什么决定？")
    aux = []
    for k, label in c["dims"].items():
        cnt = Counter(str(first[b][k]) for b in mine if b in first and first[b].get(k) is not None)
        if cnt:
            aux.append({"key": k, "label": label, "seen": dict(sorted(cnt.items()))})
            gone = [v for v in (SI.quantities().get(k) or {}).get("values") or [] if v not in cnt]
            if gone:
                ask(f"dim:{k}", f"{label}只有“{'、'.join(cnt)}”的证据，“{'、'.join(gone)}”时是否适用？")
    names = list(c["credibility"])
    lv = next((i for i, n in enumerate(names) if a["batches"] >= c["credibility"][n]["batches"] and a["times"] >= c["credibility"][n]["rounds"]), len(names))
    if a["op_scope"] == SC.STAGE and a["batches"] >= c["credibility"][names[0]]["batches"]:
        lv = 0                                            # 每批次只做一两次的操作按批次数评
    why = [f"{a['batches']}/{a['of_batches']} 个参考批次，共 {a['times']} 次"]
    if split and not ans.get("bounds"):
        lv, why = lv + 1, [*why, "各批次的界限不一致"]
    names.append("低")
    if item["status"] == "fact":
        lv, why = len(names) - 1, [*why, "没有稳定的触发条件"]
    fit = _fits(onto, a, row, first, key) if row else None
    resp = _response(row) if row else {}
    return {"batches": a["batches"], "rounds": a["times"], "credibility": names[min(lv, len(names) - 1)], "why": why, "conflicts": [], "necessary": [],
            "auxiliary": aux, "ranges": {}, "questions": q, "open": sum(not x["answer"] for x in q),
            "response": {"stats": resp, "cot_dir": {}, "n": a["times"]}, "result": None,
            "op": {"fit": fit, "compare": (row or {}).get("trigger", {}).get("compare", []), "groups": f["groups"] if f else [], "stale": row is None or row["scope"] != a["op_scope"]}}


def _explain(first: dict, groups: list[dict], dims: dict) -> str:
    """两组批次的工况标签正好不同时指出来；否则说明看不出原因。"""
    for k, label in dims.items():
        vs = [{str(first[b].get(k)) for b in g["batches"] if b in first} for g in groups]
        if all(len(v) == 1 for v in vs) and len({next(iter(v)) for v in vs}) == len(vs):
            return f"几组批次的{label}正好不同（{'；'.join(next(iter(v)) for v in vs)}），可能与此有关。"
    return "工况标签看不出原因，可能是操作习惯不同。"


def _response(row: dict) -> dict:
    """做之前与做之后约 1 分钟的变化。只说明先后，同时有提量、燃料在起作用。"""
    out = {}
    for k, v in SC.variables().items():
        if v["use"] not in ("trigger", "round") or "slope(" in v["expr"] or "swing(" in v["expr"]:
            continue
        d = [float(np.mean(y[k]) - np.mean(x[k])) for x, y in zip(row["did"], row["after"]) if x.get(k) and y.get(k)]
        if s := E.stats(d, v.get("unit")):
            out[k] = {**s, "label": f"{v['label']}变化"}
    return out


# ------------------------------------------------------------------ 回放检验
def replay(con, onto: Ontology, rounds: list[dict], os: list, rows: list[dict]) -> list[dict]:
    """在参考批次的整个阶段里每隔几秒看一次条件：成立后有没有做，做的时候成立没有。"""
    tc, oc, S = SC.cfg()["trigger"], SC.cfg()["online"], lambda s: pd.Timedelta(seconds=s)
    every = S(tc["replay_every_s"])
    first = {}
    for r in rounds:
        first.setdefault(r["batch"], r)
    out = []
    for o in os:
        a = o.attrs
        row = next((r for r in rows if r["key"] == a["op_key"]), None)
        rec = {"id": o.id, "name": o.name, "scope": a["op_scope"], "trigger": trigger_text(a), "ops": a["times"], "batches": a["batches"], "covered": None, "alone": None, "episodes": None}
        out.append(rec)
        if a["op_scope"] != SC.EVENT or not a.get("trigger") or row is None:
            continue
        eng = Engine(onto)
        pr = SI.Primer(eng, [a["trigger"]])
        ops: dict[str, list] = defaultdict(list)
        for g in row["ops"]:
            ops[g["batch"]].append((g["ts"], g["last_ts"]))
        eps, alone = 0, []
        for b in sorted({e["batch"] for e in a["evidence"]}):
            load = SC._load(onto, b)
            for s in D.segments(con, b):
                if s["kind"] != "loop" or s["code"] not in a["stages"] or not s["end_ts"]:
                    continue
                t, end, on = pd.Timestamp(s["start_ts"]), pd.Timestamp(s["end_ts"]), None
                runs = []
                while t <= end:
                    x = {"batch": b, "stage": s["code"], "round_index": [], "ts": str(t), "load_pct": [round(float(load.iloc[max(0, load.index.searchsorted(t) - 1)]), 1)]}
                    if _true(eng, pr, first, x, a["trigger"]):
                        on = [on[0] if on else t, t]
                    elif on and t - on[1] >= S(oc["clear_s"]):          # 与在线一致：短暂不成立不算结束
                        runs.append(on)
                        on = None
                    t += every
                for r in runs + ([on] if on else []):
                    eps += 1
                    if not any(r[0] - S(oc["quiet_s"]) <= g[1] and g[0] <= r[1] + S(tc["replay_after_s"]) for g in ops[b]):
                        alone.append({"batch": b, "stage": s["code"], "ts": str(r[0]), "s": round((r[1] - r[0]).total_seconds())})
        fit = _fits(onto, a, row, first, None)
        rec |= {"covered": fit["did_ok"], "episodes": eps, "alone": alone}
    return out


# ------------------------------------------------------------------ 统一的 11 项输出
def moved_out(item: dict, rows: list[dict]) -> list[str]:
    """以前写进单轮做法、现在不属于单轮级的操作（旧经验）。"""
    if item["type"] != "Experience":
        return []
    keep = {(r["symbol"], s) for r in rows if r["scope"] == SC.ROUND for s in r["stages"]}
    out = {r["symbol"] for r in rows if r["scope"] != SC.ROUND and r["key"].endswith(":loop")}
    return [SC.say(s) for s in item["attrs"].get("skeleton") or [] if s in out and (s, item["attrs"]["bind_to"]) not in keep]


def card(item: dict, r: dict | None) -> list[dict]:
    """每条经验都按同样的 11 项输出。数值沿用各自的来源标注。"""
    a, t = item["attrs"], item["type"]
    ec = D.offline_config()["extract"]
    yes = {"confirmed": "已确认", "published": "已确认并发布", "rejected": "已驳回", "withdrawn": "已撤回"}
    P = a.get("params") or {}
    par = lambda k, u: f"{_g(P[k]['median'])} {u}（常见 {_g(P[k]['p25'])}～{_g(P[k]['p75'])}）" if P.get(k) and P[k].get("median") is not None and None not in (P[k].get("p25"), P[k].get("p75")) else None
    cond = lambda e: SI.text(SI.tree(e)) if e and SI.tree(e) else e or "不限"
    seen = "；".join(f"{x['label']}{'/'.join(x['seen'])}" for x in (r or {}).get("auxiliary", []))
    limit = []
    if t == TYPE:
        stage, scope = place(a["stages"]), a["op_scope"]
        apply = f"参考批次覆盖：{seen}" if seen else "—"
        trig = trigger_text(a) or (f"{SC.PENDING}：历史上发生在进入本步后 {_span(a['where']['into_s'], 's')}，负荷 {_span(a['where']['load'], '%')}。这是发生位置，不是触发原因" if scope == SC.STAGE
                                  else f"{SC.PENDING}：{a.get('trigger_why') or '没有稳定条件'}")
        if a["trigger_state"] in (STABLE, GIVEN):
            trig += f"（{'历史统计，各批次分别检验' if a['trigger_state'] == STABLE else '专家给定'}）"
        act = action_text(a)
        freq = f"不是每轮执行；每批次 {_times(a['count'])}"
        fit = ((r or {}).get("op") or {}).get("fit")
        ver = f"{a['batches']}/{a['of_batches']} 个参考批次做过，共 {a['times']} 次" + (
            f"；条件在 {fit['did_ok']}/{fit['did']} 次操作前成立，没做的 {fit['not']} 轮里有 {fit['not_hit']} 轮也成立" if fit else "")
        limit.append("历史操作事实，不能当作规则使用" if item["status"] == "fact" else "只提示核对，不给执行按钮")
        if scope == SC.EVENT:
            limit.append("不固定在第几轮；其他阶段没有证据")
    else:
        stage, scope = place([a["bind_to"]]), SC.ROUND
        nb, nr = (r or {}).get("batches", 0), (r or {}).get("rounds", 0)
        ver = f"{nb} 个批次 {nr} 轮"
        if t == "Experience":
            apply = cond(a.get("conditions"))
            w = P.get("wait_min")
            trig = "上一轮稳定后开始（规程）" + (f"；历史上稳定后通常再等 {_g(w['p25'])}～{_g(w['p75'])} min" if w and None not in (w.get("p25"), w.get("p75")) else "")
            act = "→".join(ec["symbol_text"].get(s, s) for s in a.get("skeleton") or [])
            act += "".join(f"；{n} {x}" for n, x in (("每轮每炉膛提量", par("feed_step", "t/h")), ("燃料跟进", par("fuel_ratio", "%/(t/h)")), ("QIC 调整", par("fuel_delta", "%"))) if x)
            freq = "每轮一次"
        elif t == "StateJudgement":
            apply, trig, act, freq = f"“{a['who'].split('“')[-1].split('”')[0]}”的轮次", f"{item['name'].split('：')[-1]}，界限 {_g(a['bound']['value'])} {a['bound']['unit']}（{a['bound']['source']}）", f"不操作，只提示{a['advice']}", "每轮判断"
            limit.append("界限是历史范围的边缘，不是工艺限值")
        else:
            apply, trig, act, freq = "本阶段提量时", cond(a.get("trigger")), "不操作，只提示风险", "每轮给建议前判断"
            ver = f"{nb} 个异常批次" if nb else "—"
    st = (r or {}).get("response", {}).get("stats", {})
    order = (["o2", "nox", "draft", "cot"] if t == TYPE else ["cot_drop_max", "settle_min", "fg_p_delta"])
    f = ((a.get("found") or {}).get("var"))
    order = [f, *[x for x in order if x != f]] if f else order
    resp = "；".join(f"{st[k]['label']} {_g(st[k]['median'])} {st[k]['unit'] or ''}".strip() for k in order if k in st) or "没有可用的响应数据"
    if old := (r or {}).get("moved_out"):
        limit.append(f"做法里的“{'、'.join(old)}”现在归为事件级，这条是旧结果，建议重新提取")
    n = (r or {}).get("open", 0)
    limit.append(f"还有 {n} 项待专家确认" if n else "没有未答复的问题")
    who = a.get("confirmed_by")
    state = ("历史操作事实，未形成经验" if item["status"] == "fact" else yes.get(item["status"], "待确认")) + (f"（{who}）" if who and item["status"] in ("confirmed", "published") else "")
    return [{"label": k, "text": v} for k, v in (
        ("名称", item["name"]), ("所属投料阶段", stage), ("作用范围", scope), ("适用工况", apply), ("触发条件", trig), ("操作动作", act), ("执行频次", freq),
        ("操作后的参数响应", resp + ("（做后约 1 分钟，历史中位数）" if t == TYPE and st else "（历史中位数）" if st else "")), ("历史批次验证情况", ver), ("适用限制", "；".join(limit)), ("专家确认状态", state))]


def table(rows: list[dict]) -> list[dict]:
    """页面“操作作用范围”表。"""
    return [{k: r.get(k) for k in ("key", "symbol", "name", "stages", "scope", "suggest", "scope_by", "leading", "near", "why", "times", "batches", "of_batches", "per_batch", "each")}
            | {"state": ((r.get("trigger") or {}).get("found") and STABLE) or (SC.PENDING if r["scope"] == SC.EVENT else None),
               "item": None if r["scope"] == SC.ROUND else f"OP-{r['symbol']}" if r["key"].endswith(":loop") else f"OP-{r['stages'][0]}-{r['symbol']}"} for r in rows]
