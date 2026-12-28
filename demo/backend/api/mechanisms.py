"""“策略与机制”页面的数据（只读）：汇总当前本体版本与正在生效的配置，不改变任何逻辑。

数值全部来自本体对象和各配置的加载函数（与引擎用的是同一份）；config/mechanisms.yaml 只提供名称、单位和标记。
"""
from __future__ import annotations

import ast
from functools import lru_cache
from typing import Any

import yaml
from fastapi import APIRouter

from .. import paths
from ..offline import data as D
from ..offline import scope as OS
from ..online.monitor import Monitor
from ..ontology.explain import Explainer
from ..ontology.model import Ontology
from ..predictor.fopdt import online_config

router = APIRouter(prefix="/api/meta")
ctx: dict = {}                       # main.py 注入 onto(version)

FILES = {"offline": "offline.yaml", "online": "online.yaml", "variables": "variables.yaml", "round": "ontology/process/sfc.yaml"}
_MISSING = object()


@lru_cache(maxsize=1)
def labels() -> dict:
    """说明文字随程序走，始终用出厂的那份。"""
    with open(paths.resource_dir() / "mechanisms.yaml", encoding="utf-8") as f:
        return yaml.safe_load(f)


def _get(c: Any, path: str) -> Any:
    for k in path.split("."):
        if not isinstance(c, dict) or k not in c:
            return _MISSING
        c = c[k]
    return c


def _g(x: Any, pct: bool = False) -> str:
    if isinstance(x, bool) or not isinstance(x, (int, float)):
        return str(x)
    return f"{round(x * 100, 6) if pct else x:g}" if abs(x) < 1e6 else str(x)


def show(r: dict, v: Any) -> str:
    pct = bool(r.get("pct"))
    if isinstance(v, bool):
        return "是" if v else "否"
    if isinstance(v, dict):
        return r["text"].format(**{k: _g(x, pct) for k, x in v.items()})
    if isinstance(v, list):
        qs = D.offline_config()["situation"]["quantities"]
        v = [r.get("say", {}).get(x, x) if isinstance(x, str) else x for x in v]
        s = "～".join(_g(x, pct) for x in v) if r.get("span") else "、".join(qs.get(x, {}).get("label", str(x)) if r.get("names") else _g(x, pct) for x in v)
    else:
        s = _g(v, pct)
    return r.get("text", "{v}").format(v=s)


def tables(onto: Ontology) -> list[dict]:
    src = {"offline": D.offline_config(), "online": online_config(), "variables": OS.cfg(), "round": onto.meta.get("round", {})}
    out = []
    for t in labels()["tables"]:
        rows = []
        for r in t["rows"]:
            v = _get(src[t["file"]], r["path"])
            rows.append({"path": r["path"], "label": r["label"], "value": None if v is _MISSING else v,
                         "text": "未配置" if v is _MISSING else show(r, v), "mark": r.get("mark"), "unused": bool(r.get("unused"))})
        out.append({"id": t["id"], "module": t["module"], "title": t["title"], "note": t.get("note"), "file": FILES[t["file"]], "rows": rows})
    return out


def _segmentation(onto: Ontology, ex: Explainer) -> dict:
    kinds = D.ui_config()["loop_kind_names"]
    steps = []
    for sid in onto.sfc_sequence():
        s = onto[sid]
        crit = {onto[c].attrs["purpose"]: onto[c].attrs["expr"] for c in onto.out(sid, "has_criterion")}
        use = [p for p in ("exit", "done", "done_manual", "done_inferred") if p in crit]          # 与 SFC 运行器一致；gate 不参与推进
        permit = s.attrs.get("permit")
        steps.append({"id": sid, "code": s.attrs["code"], "loop": s.type == "LoopBlock", "range": s.attrs.get("range"),
                      "field": s.attrs.get("actor") == "field", "leading": [OS.say(x) for x in s.attrs.get("leading", [])],
                      "criteria": [{"purpose": p, "expr": crit[p], "text": ex.text(crit[p])} for p in use],
                      "permit": {"auto": [x["text"] for x in permit["auto"]], "manual": [x["text"] for x in permit["manual"]]} if permit else None})
    parts = lambda c: {"id": c, "expr": onto[c].attrs["expr"], **(ex.parts(onto[c].attrs["expr"]) or {"head": "", "items": []})} if c in onto.objects else None
    return {"steps": steps, "steady": parts("CRIT:steady"), "abort": parts("CRIT:abort"),
            "symbols": [{"loop": kinds.get(r["loop_kind"], r["loop_kind"]), "direction": {"up": "增大", "down": "减小"}.get(r["direction"], "增大或减小"),
                         "symbol": r["symbol"], "text": OS.say(r["symbol"]), "in_block": r.get("in_block")} for r in onto.meta.get("symbols", [])]}


def _rules(onto: Ontology) -> list[dict]:
    order = onto.sfc_sequence()
    out = [{"id": r.id, "code": onto[s].attrs["code"], "text": r.attrs.get("text") or r.attrs.get("action"),
            "loop": onto[s].type == "LoopBlock", "applies_when": r.attrs.get("applies_when"), "applies_text": r.attrs.get("applies_text"), "at": order.index(s)}
           for r in onto.by_type("Rule") for s in onto.out(r.id, "bound_to")]
    return [{k: v for k, v in r.items() if k != "at"} for r in sorted(out, key=lambda r: (r["at"], r["id"]))]


def _constraints(onto: Ontology) -> dict:
    items = []
    for c in onto.by_type("Constraint"):
        a = c.attrs
        role = a["input"].split(".")[-1]
        yellow, red = (None if x is None else round(x, 4) for x in Monitor.thresholds(a))
        items.append({"id": c.id, "name": c.name, "interlock": bool(a.get("interlock")), "cross": bool(a.get("for_each")), "op": a["op"], "limit": a["limit"],
                      "limit_by_furnace": a.get("limit_by_furnace"), "yellow": yellow, "red": red, "delay_s": a.get("delay_s"),
                      "unit": next((s.attrs.get("unit") for s in onto.by_type("Signal") if s.attrs.get("role") == role), "") or "",
                      "action": "；".join(onto[i].attrs.get("action", "") for i in onto.out(c.id, "implements")),
                      "codes": [onto[s].attrs["code"] for s in onto.out(c.id, "bound_to")]})
    n = lambda f: sum(1 for i in items if f(i))
    return {"total": len(items), "interlock": n(lambda i: i["interlock"] and not i["cross"]), "cross": n(lambda i: i["cross"]),
            "procedure": n(lambda i: not i["interlock"]), "items": items}


def _assumed(onto: Ontology, seg: dict, rules: list, cons: dict, tbs: list) -> list[dict]:
    """目前用演示值的阈值清单。本体里的几组在 sfc.yaml / rules.yaml / constraints.yaml 文件说明里注明为【假设】。"""
    out = []
    add = lambda what, text, file, mark="assumed": out.append({"what": what, "text": text, "file": file, "mark": mark})
    sfc = "ontology/process/sfc.yaml"
    st = seg["steady"]
    if st:
        add("稳态判据", f"{st['head']}：{'；'.join(st['items'])}" if st["items"] else None, sfc)
    add("各步序的完成 / 退出判据", "数值见“阶段与轮次”一节的步序流转表", sfc)
    for p in onto.by_type("Param"):
        if p.id == "PARAM:cot_design":
            add("COT 设计值", f"{p.attrs['value']:g} {p.attrs.get('unit', '')}".strip(), sfc)
    hv = onto.get("DER:hv_level")
    if hv:
        cut = sorted({n.value for n in ast.walk(ast.parse(hv.attrs["expr"], mode="eval")) if isinstance(n, ast.Constant) and isinstance(n.value, (int, float))})
        add("热值低 / 正常 / 高的分界", "、".join(f"{x:g}" for x in cut), "ontology/instances.yaml")
    add("默认规则的幅度、延时和等待", f"{sum(r['loop'] for r in rules)} 条提量 / 升 COT 规则，见“推荐与兜底”一节", "ontology/process/rules.yaml")
    for t in dict.fromkeys(r["applies_text"] for r in rules if r["applies_text"]):
        add("默认规则的适用范围", t.replace("【假设】", ""), "ontology/process/rules.yaml")
    add("约束的黄区 / 红区余量", f"{sum(i['yellow'] is not None for i in cons['items'])} 条约束，见“推荐与兜底”一节。联锁限值本身另有来源", "ontology/process/constraints.yaml")
    for t in tbs:
        for r in t["rows"]:
            if r["mark"] and not r["unused"]:
                add(f"{t['title']}：{r['label']}", r["text"], t["file"], r["mark"])
    return sorted(out, key=lambda x: x["mark"] != "assumed")


@router.get("/mechanisms")
def mechanisms() -> dict:
    onto = ctx["onto"](None)
    seg = _segmentation(onto, Explainer(onto, D.ui_config(), D.offline_config()["situation"]["quantities"]))
    tbs, rules, cons = tables(onto), _rules(onto), _constraints(onto)
    dyn = D.offline_config()["dynamic"]
    return {"version": onto.version, "segmentation": seg, "tables": tbs, "rules": rules, "constraints": cons,
            "judgements": [{"name": k["name"], "advice": k["advice"], "practices": [dyn["practices"][p][1] for p in k["practices"]],
                            "basis": {"max": "参考轮的历史最大值", "p25": "参考轮常见范围的下限"}.get(k["stat"], k["stat"])} for k in dyn["kinds"].values()],
            "option_max": online_config().get("option", {}).get("max", 1),
            "assumed": _assumed(onto, seg, rules, cons, tbs)}
