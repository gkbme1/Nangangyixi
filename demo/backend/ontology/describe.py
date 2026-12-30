"""本体对象 → 中文说明（只用于显示，只读）。

名称取自 config/ontology_view.yaml 与 ui.yaml，数值取自对象本身。没有登记名称的属性归到 other，
不丢掉也不猜；表达式原文放在 raw，由页面收在次要位置。
"""
from __future__ import annotations

from functools import lru_cache
from typing import Any

import yaml

from .. import paths
from .explain import Explainer
from .model import Ontology

KNOWLEDGE = ("Rule", "Experience", "OpExperience", "StateJudgement", "RiskPattern")
EQUIPMENT = ("SharedSystem", "Furnace", "Hearth", "Coil", "ControlLoop", "Valve")


@lru_cache(maxsize=1)
def names() -> dict:
    with open(paths.resource_dir() / "ontology_view.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def num(x: Any) -> str:
    return f"{x:.10g}" if isinstance(x, (int, float)) and not isinstance(x, bool) else str(x)


def plain(v: Any) -> str:
    """没有登记写法的值：展开成“键 值”，不输出 JSON。"""
    if isinstance(v, dict):
        return "；".join(f"{k} {plain(x)}" for k, x in v.items())
    if isinstance(v, (list, tuple)):
        return "、".join(plain(x) for x in v)
    return "是" if v is True else "否" if v is False else "—" if v is None else num(v)


def _unit(v: Any, u: str | None) -> str:
    return f"{num(v)}{'' if not u else u if u == '%' else ' ' + u}"


def constraint_row(onto: Ontology, cid: str) -> dict:
    """一条约束的限值、提醒余量、越过后的动作。"""
    from ..online.monitor import Monitor
    c, a = onto[cid], onto[cid].attrs
    role = a["input"].split(".")[-1]
    yellow, red = (None if x is None else round(x, 4) for x in Monitor.thresholds(a))
    return {"id": cid, "name": c.name, "interlock": bool(a.get("interlock")), "cross": bool(a.get("for_each")), "op": a["op"], "limit": a["limit"],
            "limit_by_furnace": a.get("limit_by_furnace"), "yellow": yellow, "red": red, "delay_s": a.get("delay_s"),
            "unit": next((s.attrs.get("unit") for s in onto.by_type("Signal") if s.attrs.get("role") == role), "") or "",
            "action": "；".join(onto[i].attrs.get("action", "") for i in onto.out(cid, "implements")),
            "codes": [onto[s].attrs["code"] for s in onto.out(cid, "bound_to")]}


def limit_text(r: dict) -> str:
    lim = f"{num(r['limit'][0])}～{num(r['limit'][1])}" if isinstance(r["limit"], list) else f"{'≥' if r['op'] == 'ge' else '≤'} {num(r['limit'])}"
    return lim + (f" {r['unit']}" if r["unit"] not in ("", "%") else r["unit"])


class Describer:
    def __init__(self, onto: Ontology):
        from ..offline import data as D
        from ..offline import scope as OS
        self.o, self.ui, self.n = onto, D.ui_config(), names()
        self.off, self.say = D.offline_config(), OS.say
        self.ex = Explainer(onto, self.ui, self.off["situation"]["quantities"])
        self.roles = {**self.n["role_names"], **self.ui["role_names"]}

    # ---------------------------------------------------------------- 名称
    def step(self, code: str) -> str:
        c = self.ui["codes"].get(code)
        return f"{c['no']} {c['name']}" if c else code

    def loop_kind(self, k: str) -> str:
        return self.ui["loop_kind_names"].get(k, k)

    def role(self, r: str | None) -> str:
        return self.roles.get(r, r or "信号")

    def label(self, oid: str) -> str:
        x, a = self.o[oid], self.o[oid].attrs
        t = x.type
        if t in ("Step", "LoopBlock"):
            return self.step(a["code"])
        if t == "Signal":
            return f"{self.role(a.get('role'))} {oid}"
        if t == "ControlLoop":
            return f"{self.loop_kind(a['kind'])} {a.get('tag', oid)}"
        if t == "Derived":
            return self.n["derived"].get(x.name, {}).get("label", x.name)
        if t == "Param":
            return self.n["params"].get(x.name, x.name)
        if t == "Criterion":
            p = self.n["purposes"].get(a.get("purpose"), "判据")
            own = self.o.inn(oid, "has_criterion")
            return f"{self.step(self.o[own[0]].attrs['code'])}：{p}" if own else p
        if t == "Rule":
            own = self.o.out(oid, "bound_to")
            return f"默认规则：{self.step(self.o[own[0]].attrs['code'])}" if own else "默认规则"
        if t == "Hearth":
            return f"{oid.split('/')[0]} 炉膛 {a.get('hearth', '')}".strip()
        return x.name or oid

    def brief(self, oid: str) -> dict:
        return {"id": oid, "label": self.label(oid), "type": self.o[oid].type}

    def cond(self, e: str | None) -> str | None:
        """适用条件译文；译不了返回 None。"""
        from ..offline import situation as SI
        t = SI.tree(e) if e else None
        return SI.text(t) if t else self.ex.text(e)

    def params(self, p: dict | None) -> list[dict]:
        """规则参数是单值；经验参数是中位数 + 常见范围。"""
        out = []
        for k, v in (p or {}).items():
            name, unit = self.n["param_names"].get(k, [k, ""])
            st = v if isinstance(v, dict) else {"median": v}
            unit = st.get("unit") or unit
            m, lo, hi = st.get("median"), st.get("p25"), st.get("p75")
            out.append({"key": k, "label": name, "value": "—" if m is None else _unit(m, unit),
                        "range": f"{num(lo)}～{num(hi)}" if None not in (lo, hi) and lo != hi else None,
                        "note": "先加燃料、后提量" if k == "fuel_delay_s" and m is not None and m < 0 else None})
        return out

    # ---------------------------------------------------------------- 详情
    def view(self, oid: str) -> dict:
        x = self.o[oid]
        a, t = dict(x.attrs), x.type
        facts: list[dict] = []
        raw: list[dict] = []
        pop = lambda k: a.pop(k, None)

        def add(label, v):
            if v not in (None, "", []):
                facts.append({"label": label, "value": v if isinstance(v, str) else plain(v)})

        def orig(label, v):
            if v:
                raw.append({"label": label, "text": str(v)})

        out: dict = {**self.brief(oid), "summary": None, "criterion": None, "params": [], "roles": []}
        for r, sig in (pop("roles") or {}).items():
            out["roles"].append({"label": self.role(r), "signals": sig if isinstance(sig, list) else [sig]})

        if t in ("Step", "LoopBlock"):
            pop("code")
            add("规程操作", pop("name"))
            add("类型", "循环步，逐轮进行" if t == "LoopBlock" else "普通步")
            who = pop("actor")
            add("执行人", {"board": "内操", "field": "外操"}.get(who, who))
            r = pop("range")
            add("负荷范围", f"{num(r.get('load_min', 0))}～{num(r['load_max'])}%" if r else None)
            add("主导动作", "、".join(self.say(s) for s in pop("leading") or []))
            m = pop("std_min")
            add("标准用时", f"{num(m)} 分钟" if m else None)
            c = pop("confirm")
            add("人工确认", c["text"] if c else None)
            for key, label in (("permit", "进入条件"), ("post_check", "完成后检查")):
                p = pop(key) or {}
                add(f"{label}（自动判断）", "；".join(i["text"] for i in p.get("auto", [])))
                add(f"{label}（人工确认）", "；".join(i["text"] for i in p.get("manual", [])))
                for i in p.get("auto", []):
                    orig(i["text"], i.get("expr"))
        elif t == "Criterion":
            e = pop("expr")
            out["criterion"] = self.criterion(e)
            pop("purpose")
            add("说明", pop("note"))
            orig("判据", e)
        elif t == "Derived":
            e, d = pop("expr"), self.n["derived"].get(x.name, {})
            add("怎么算", d.get("how") if d.get("expr", e) == e else None)
            add("单位", {"-": None}.get(u := pop("unit"), u))
            s = pop("scope")
            add("范围", {"furnace": "每台炉一个值", "hearth": "每个炉膛一个值", "global": "全装置一个值"}.get(s, s))
            orig("算式", e)
        elif t == "Param":
            add("数值", _unit(pop("value"), pop("unit")))
        elif t == "Constraint":
            r = constraint_row(self.o, oid)
            role = a["input"].split(".")[-1]
            add("监视", ("同一公用系统供给的其他炉的" if r["cross"] else "") + self.role(role))
            add("多块表时", "三取二，取中间值" if a.get("vote") else None)
            add("规程范围" if not r["interlock"] and isinstance(r["limit"], list) else "规程限值" if not r["interlock"] else "联锁限值", limit_text(r))
            for f, val in (r["limit_by_furnace"] or {}).items():
                add(f"{f} 的限值", _unit(val, r["unit"]))
            add("持续时间", f"{num(r['delay_s'])} 秒" if r["delay_s"] else None)
            add("黄区余量", _unit(r["yellow"], r["unit"]) if r["yellow"] is not None else None)
            add("红区余量", _unit(r["red"], r["unit"]) if r["red"] is not None else None)
            add("越过后", r["action"] or "提示超出规程范围")
            orig("后果判定", a.get("consequence_expr"))
            orig("监视对象", " / ".join(str(a[k]) for k in ("for_each", "input") if a.get(k)))
            for k in ("input", "vote", "op", "limit", "limit_by_furnace", "delay_s", "warn", "consequence_expr", "for_each", "interlock", "first_out"):
                pop(k)
        elif t == "Interlock":
            add("动作", pop("action"))
            p = pop("protects")
            add("保护对象", {"furnace": "所在的裂解炉"}.get(p, p))
        elif t == "Source":
            add("类别", pop("kind"))
            r = pop("ref")
            add("出处", r if r != x.name else None)
            add("原文摘录", pop("quote"))
        elif t == "Signal":
            r, u = pop("role"), pop("unit") or ""
            add("测量内容", self.role(r))
            opts = self.ui["role_options"].get(r)
            add("取值", "，".join(f"{num(k)} {n}" for k, n in opts) if opts else None)
            add("单位", u if "=" not in u else None)
            add("冗余", pop("redundancy"))
            pop("tag")
        elif t == "ControlLoop":
            add("功能", self.loop_kind(pop("kind")))
            for k, label in (("pv", "测量值"), ("sp", "设定值"), ("op", "输出"), ("mode", "手自动状态")):
                add(label, pop(k))
            pop("tag")
        elif t == "Valve":
            add("阀位反馈", pop("feedback"))
            pop("tag")
        elif t == "Burner":
            add("编号", pop("no"))
            add("点火顺序", f"第 {n} 支" if (n := pop("ignition_order")) else None)
        elif t == "Furnace":
            add("设计进料量", f"{num(d)} t/h" if (d := pop("design_feed")) else None)
            for k in ("pfx", "ref_roles", "template", "affected"):
                pop(k)
        elif t == "Hearth":
            add("炉管组", f"{len(pop('coils') or [])} 组")
            add("下游设备", pop("downstream"))
            pop("hearth")
        elif t == "Coil":
            add("组号", pop("coil"))
        elif t in KNOWLEDGE:
            self._knowledge(t, a, out, add, orig, pop)
        out["facts"], out["raw"] = facts, raw
        out["other"] = [{"label": k, "value": plain(v)} for k, v in a.items()]
        out["steps"] = [s for s in self.o.out(oid, "bound_to") + self.o.inn(oid, "has_criterion")] if t != "Step" else []
        return out

    def _knowledge(self, t, a, out, add, orig, pop) -> None:
        out["summary"] = pop("text") or pop("message") or pop("action")
        out["params"] = self.params(pop("params"))
        lv, sug = pop("level"), pop("level_suggested")
        add("推荐级别", lv or (f"{sug}（系统初值）" if sug else None))
        add("提示", pop("advice"))
        add("作用范围", pop("op_scope"))
        add("范围依据", pop("scope_why"))
        cond, trig = pop("conditions"), pop("trigger")
        add("适用条件", self.cond(cond) if cond else pop("applies_text"))
        orig("适用条件", cond or pop("applies_when"))
        if trig:
            add("触发条件", self.cond(trig))                 # 逐秒跟踪的动态判断译不成一句条件，由上面的总结说明
            orig("触发条件", trig)
        add("触发依据", pop("trigger_state"))
        add("动作顺序", " → ".join(self.say(s) for s in pop("skeleton") or []))
        d = pop("damper_rule")
        add("风门调整", f"{d['text'] if isinstance(d, dict) else d}（氧含量越过界限时提示，不随每轮执行）" if d else None)
        add("补充", pop("hint"))
        act = pop("action")
        if isinstance(act, dict):                             # 操作时机型：历史上每次动多少
            for k, label in (("delta", "每次调整"), ("to", "调整后")):
                s = act.get(k) or {}
                if act.get("unit") and s.get("median") is not None:
                    add(label, _unit(s["median"], act["unit"]) + ("" if s["p25"] == s["p75"] else f"（常见 {num(s['p25'])}～{num(s['p75'])}）"))
        elif act and act != out["summary"]:
            add("动作", act)
        b = pop("bound")
        if b:
            s = b.get("stat") or {}
            add("界限", _unit(b["value"], b.get("unit")) + f"（{b['source']}）")
            add("历史常见范围", f"{num(s['p25'])}～{num(s['p75'])} {b.get('unit') or ''}".strip() if s.get("p25") is not None else None)
        for k, v in {**(pop("effect") or {}), **(pop("observed") or {})}.items():
            if k in self.n["effect_names"] and v is not None:
                add(self.n["effect_names"][k][0], _unit(v, self.n["effect_names"][k][1]))
        ev = pop("evidence") or []
        n = sum(len(e.get("rounds") or e.get("at") or []) for e in ev)
        if ev:
            add("证据", f"{len(ev)} 个批次，{n} {'次操作' if t == 'OpExperience' else '轮'}")
            add("证据批次", "、".join(e["batch"] for e in ev))
        for k, v in (pop("scope") or {}).items():
            dims = self.off["evidence"]["dims"]
            add(f"证据覆盖的{dims.get(k, k)}", "、".join(f"{w}（{c} 批）" for w, c in v.items()))
        for k, v in (pop("range") or {}).items():
            q = self.off["situation"]["quantities"].get(k, {})
            add(f"已确认的{q.get('label', k)}范围", f"{num(v[0])}～{num(v[1])}")
        add("确认人", pop("confirmed_by"))
        add("提取人", pop("distilled_by"))
        add("提取时的本体版本", pop("extracted_from"))
        # 已在关系、总结或上面各项里体现的内部字段
        for k in ("bind_to", "acts_on", "acts_on_kinds", "sources", "hv_level", "pooled", "origin", "kind", "practice", "who", "log", "holdout", "value", "tpl",
                  "batches", "of_batches", "times", "count", "found", "op_key", "op_scope_by", "stages", "symbol", "trigger_why", "trigger_by", "where",
                  "answers", "note", "chosen", "split_from", "split_by", "split_why", "stated", "measured", "applies_when", "applies_text", "text", "message"):
            pop(k)

    def criterion(self, e: str | None) -> dict | None:
        p = self.ex.parts(e)
        return p and {**p, "text": self.ex.text(e)}

    # ---------------------------------------------------------------- 关系
    def phrase(self, rel: str, direction: str) -> str:
        p = self.n["relations"].get(rel)
        return p[direction == "in"] if p else self.o.types["relations"][rel]["label"]

    def constraint(self, cid: str) -> dict:
        r = constraint_row(self.o, cid)
        role = self.o[cid].attrs["input"].split(".")[-1]
        return {**r, "limit_text": limit_text(r), "input": self.role(role), "action": r["action"] or "提示超出规程范围",
                "sources": [self.brief(s) | {"quote": self.o[s].attrs.get("quote")} for s in self.o.out(cid, "derived_from")]}

    def signals_of(self, oid: str) -> set[str]:
        """设备、回路自己的测点；炉膛连同炉管组，裂解炉连同炉膛。"""
        o, t = self.o, self.o[oid].type
        if t == "Signal":
            return {oid}
        sig = set(o.inn(oid, "measures")) | set(o.out(oid, "has_signal"))
        for c in o.out(oid, "contains", "Hearth") + o.out(oid, "contains", "Coil"):
            sig |= self.signals_of(c)
        for lp in o.inn(oid, "controls"):
            sig |= set(o.out(lp, "has_signal"))
        return sig

    def constraints_of(self, oid: str) -> list[dict]:
        """监视它测点的约束；回路和阀门按所控制的设备算；跨炉约束算到它依据的公用系统上。"""
        o, t = self.o, self.o[oid].type
        eq = [oid, *(o.out(oid, "controls") if t in ("ControlLoop", "Valve") else [])]
        cs = {c for e in eq for s in self.signals_of(e) for c in o.inn(s, "input")}
        if t == "SharedSystem":
            cs |= {c.id for c in o.by_type("Constraint") if oid in str(c.attrs.get("for_each", ""))}
        return [self.constraint(c) for c in sorted(cs)]

    def chain(self, sid: str) -> dict:
        """步序 → 判据、规则、经验、约束 → 回路 → 信号，口径与 Ontology.related 一致。"""
        o, rel = self.o, self.o.related(sid)
        bound = o.inn(sid, "bound_to")
        know = [*o.out(sid, "has_criterion"), *bound]
        own = o.signals_closure(o.out(sid, "has_criterion") + [b for b in bound if o[b].type == "Constraint"])
        loops: dict[str, dict] = {}
        for l in rel["loops"]:
            k = o[l].attrs["kind"]
            g = loops.setdefault(k, {"kind": k, "name": self.loop_kind(k), "items": [], "via": []})
            via = [b for b in bound if l in o.out(b, "acts_on")]
            g["items"].append({"id": l, "furnace": self.furnace_of(l), "read": bool(own & set(o.out(l, "has_signal")))})
            g["via"] += [b for b in via if b not in g["via"]]
        sigs: dict[str, dict] = {}
        for s in rel["signals"]:
            r = o[s].attrs.get("role")
            u = o[s].attrs.get("unit") or ""
            sigs.setdefault(r, {"role": r, "name": self.role(r), "unit": "" if "=" in u else u, "items": []})["items"].append(s)
        order = list(self.ui["loop_kind_names"])
        return {"knowledge": [self.brief(k) for k in know],
                "loops": sorted(loops.values(), key=lambda g: order.index(g["kind"]) if g["kind"] in order else 99),
                "signals": sorted(sigs.values(), key=lambda g: (-len(g["items"]), g["name"])),
                "n_loops": len(rel["loops"]), "n_signals": len(rel["signals"])}

    def furnace_of(self, oid: str) -> str | None:
        t = self.o[oid].type
        if t == "Furnace":
            return oid
        up = self.o.out(oid, "controls") if t in ("ControlLoop", "Valve") else self.o.inn(oid, "contains")
        return next((f for u in up if (f := self.furnace_of(u))), None)

    # ---------------------------------------------------------------- 装置拓扑
    def topology(self) -> dict:
        o = self.o
        order = list(self.ui["loop_kind_names"])

        def loops(ids) -> list[dict]:
            by: dict[str, list[str]] = {}
            for l in sorted({l for i in ids for l in o.inn(i, "controls", "ControlLoop")}):
                by.setdefault(o[l].attrs["kind"], []).append(l)
            return [{"kind": k, "name": self.loop_kind(k), "items": by[k]} for k in sorted(by, key=lambda k: order.index(k) if k in order else 99)]

        def hearth(h) -> dict:
            coils = o.out(h, "contains", "Coil")
            return {**self.brief(h), "short": f"炉膛 {o[h].attrs.get('hearth', '')}".strip(), "downstream": o[h].attrs.get("downstream"),
                    "coils": [{"id": c, "label": f"{o[c].attrs.get('coil', '')} 组"} for c in coils],
                    "burners": o.out(h, "contains", "Burner"),
                    "valves": [{"id": v, "label": o[v].name.replace(o[v].attrs.get("tag", ""), "").strip()} for v in o.inn(h, "controls", "Valve")],
                    "loops": loops([h, *coils]), "n_signals": len(self.signals_of(h))}
        return {"systems": [{**self.brief(s.id), "supplies": o.out(s.id, "supplies"), "signals": [self.brief(x) for x in sorted(self.signals_of(s.id))]}
                            for s in o.by_type("SharedSystem")],
                "furnaces": [{**self.brief(f.id), "main": f.id == o.meta.get("main_furnace"), "design_feed": f.attrs.get("design_feed"),
                              "hearths": [hearth(h) for h in o.hearths(f.id)], "loops": loops([f.id]), "n_signals": len(self.signals_of(f.id)),
                              "own_signals": len(o.inn(f.id, "measures")), "interlocks": o.inn(f.id, "protects")} for f in o.furnaces(True)]}
