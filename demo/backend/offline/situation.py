"""经验的“当前情况”：条件组 ⇄ 本体表达式 ⇄ 文字，以及用历史轮试算。

条件组（页面编辑的形式）：
  组    {"join": "and" | "or", "items": [组或条件, …]}
  条件  {"q": 判定量, "op": gt/ge/lt/le/between/eq/ne, "value": 数值 | 可选值 | [下限, 上限] | {"limit": 限值名, "offset": 数},
         "scope": both | any（炉膛量）, "hold_s": 持续秒数}
只存表达式（attrs.conditions / trigger），条件组每次由表达式还原，不会出现两份不一致。
"""
from __future__ import annotations

import ast
import re
import threading

import numpy as np
import pandas as pd

from ..engine.expr import Engine, ExprError, Held, Sig
from ..ontology.model import Ontology
from ..store.timeseries import read_wide
from . import data as D

OPS = {"gt": (">", "大于"), "ge": (">=", "不低于"), "lt": ("<", "小于"), "le": ("<=", "不高于")}
SCOPE = {"both": "两炉膛", "any": "任一炉膛"}


def cfg() -> dict:
    return D.offline_config()["situation"]


def quantities() -> dict[str, dict]:
    return cfg()["quantities"]


def catalog(onto: Ontology) -> dict:
    """页面的可选项；限值带上本体里的当前数值。"""
    eng = Engine(onto)
    out = []
    for k, q in quantities().items():
        lim = {n: eng.eval(_limit(a)) for n, a in (q.get("limits") or {}).items()}
        out.append({"id": k, **{x: q.get(x) for x in ("group", "label", "unit", "per", "values", "note")}, "risk": bool(q.get("risk")), "hold": can_hold(k), "limits": lim})
    return {"quantities": out, "max_hold_s": cfg()["max_hold_s"], "max_depth": cfg()["max_depth"]}


# ------------------------------------------------------------------ 整理与校验
def is_group(t) -> bool:
    return isinstance(t, dict) and "items" in t


def leaves(t) -> list[dict]:
    if not t:
        return []
    return [x for i in t["items"] for x in leaves(i)] if is_group(t) else [t]


def _num(v):
    if isinstance(v, bool) or v is None or v == "":
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    return (int(x) if x == int(x) else x) if abs(x) < 1e6 else None


def clean(t, depth: int = 0):
    """只留认识的字段；空组去掉，只有一项的内层组展开。没填完的条件保留，由 problems() 指出。"""
    if not isinstance(t, dict) or depth > 8:
        return None
    if is_group(t):
        items = [c for i in (t["items"] if isinstance(t["items"], list) else []) if (c := clean(i, depth + 1))]
        if not items:
            return None
        if depth and len(items) == 1:
            return items[0]
        join = "or" if t.get("join") == "or" and len(items) > 1 else "and"
        flat = []                                       # 同类嵌套没有意义，合并到一层
        for i in items:
            flat += i["items"] if is_group(i) and i["join"] == join else [i]
        return {"join": join, "items": flat}
    s = lambda x: x if isinstance(x, str) else ""       # 输入可能来自 AI，类型不可信
    q = quantities().get(s(t.get("q")))
    if not q:
        return None
    v, op = t.get("value"), s(t.get("op"))
    out = {"q": t["q"]}
    if q.get("values"):
        out |= {"op": "ne" if op == "ne" else "eq", "value": v if v in q["values"] else None}
    elif op == "between":
        v = v if isinstance(v, list) and len(v) == 2 else [None, None]
        out |= {"op": op, "value": [_num(v[0]), _num(v[1])]}
    else:
        out["op"] = op if op in OPS else "ge"
        if isinstance(v, dict):
            out["value"] = {"limit": v["limit"], "offset": _num(v.get("offset")) or 0} if s(v.get("limit")) in (q.get("limits") or {}) else None
        else:
            out["value"] = _num(v)
    if q.get("per") == "hearth":
        out["scope"] = "any" if t.get("scope") == "any" else "both"
    h = _num(t.get("hold_s"))
    if h and h > 0 and can_hold(t["q"]):
        out["hold_s"] = h
    out = out if depth else {"join": "and", "items": [out]}
    return out


def can_hold(q: str) -> bool:
    """能逐秒观察的量才有“持续”。工况标签、轮次、建议幅度没有。"""
    x = quantities()[q]
    return x.get("per") == "hearth" or x["group"] == "全炉"


def problems(t, risk: bool = False) -> list[str]:
    if not t:
        return []
    c, err = cfg(), []
    ls = leaves(t)
    if len(ls) > c["max_conditions"]:
        err.append(f"条件最多 {c['max_conditions']} 条")
    deep = lambda x: 1 + max((deep(i) for i in x["items"]), default=0) if is_group(x) else 0
    if deep(t) > c["max_depth"]:
        err.append(f"条件组最多嵌套 {c['max_depth']} 层")
    for x in ls:
        q, v = quantities()[x["q"]], x["value"]
        if q.get("risk") and not risk:
            err.append(f"“{q['label']}”只能用于风险经验")
        if v is None or (isinstance(v, list) and None in v):
            err.append(f"“{q['label']}”还没有填完")
        elif isinstance(v, list) and v[0] >= v[1]:
            err.append(f"“{q['label']}”的范围不对：下限要小于上限")
        if x.get("hold_s", 0) > c["max_hold_s"]:
            err.append(f"“{q['label']}”的持续时间最长 {c['max_hold_s'] / 60:g} 分钟")
    return list(dict.fromkeys(err))


# ------------------------------------------------------------------ 条件组 → 表达式
def _limit(a: list) -> str:
    return "limit(" + ", ".join(f"'{x}'" for x in a) + ")"


def _g(x) -> str:
    return f"{x:.10g}"


def _value(q: dict, v) -> str:
    if isinstance(v, str):
        return f"'{v}'"
    if isinstance(v, dict):
        o = v["offset"]
        return _limit(q["limits"][v["limit"]]) + (f" {'+' if o > 0 else '-'} {_g(abs(o))}" if o else "")
    return _g(v)


def leaf_expr(x: dict) -> str:
    q, v = quantities()[x["q"]], x["value"]
    if x["op"] == "between":
        s = f"{_g(v[0])} <= {q['expr']} < {_g(v[1])}"
    else:
        s = f"{q['expr']} {({'eq': '==', 'ne': '!='} | {k: o[0] for k, o in OPS.items()})[x['op']]} {_value(q, v)}"
    if x.get("scope") == "both":
        s = f"both({s})"
    elif x.get("scope") == "any":
        s = f"not both(not {s})"
    return f"hold({s}, {_g(x['hold_s'])})" if x.get("hold_s") else s


def expr(t) -> str:
    if not t:
        return ""
    if not is_group(t):
        return leaf_expr(t)
    return f" {t['join']} ".join(f"({expr(i)})" if is_group(i) else expr(i) for i in t["items"])


def both_exprs(a: str, b: str) -> str:
    """两个条件同时成立。"""
    p = lambda s: f"({s})" if isinstance(ast.parse(s, mode="eval").body, ast.BoolOp) and isinstance(ast.parse(s, mode="eval").body.op, ast.Or) else s
    return " and ".join(p(s) for s in (a, b) if s)


# ------------------------------------------------------------------ 表达式 → 条件组
class _No(Exception):
    pass


def tree(e: str | None):
    """还原条件组；手写的、条件组表示不了的表达式返回 None（页面按原文显示）。"""
    if not e:
        return None
    try:
        t = clean(_tree(ast.parse(e.strip(), mode="eval").body))
        return t if t and not problems(t, True) else None
    except (_No, SyntaxError):
        return None


def _tree(n):
    if isinstance(n, ast.BoolOp):
        return {"join": "and" if isinstance(n.op, ast.And) else "or", "items": [_tree(v) for v in n.values]}
    x = {}
    call = lambda m, f: isinstance(m, ast.Call) and isinstance(m.func, ast.Name) and m.func.id == f
    if call(n, "hold") and isinstance(n.args[1], ast.Constant):
        x["hold_s"], n = n.args[1].value, n.args[0]
    if call(n, "both"):
        x["scope"], n = "both", n.args[0]
    elif isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not) and call(n.operand, "both") \
            and isinstance(n.operand.args[0], ast.UnaryOp) and isinstance(n.operand.args[0].op, ast.Not):
        x["scope"], n = "any", n.operand.args[0].operand
    if not isinstance(n, ast.Compare):
        raise _No
    names = {type(ast.parse(f"a {s} b", mode="eval").body.ops[0]): k for k, (s, _) in OPS.items()} | {ast.Eq: "eq", ast.NotEq: "ne"}
    if len(n.ops) == 2:
        if not (isinstance(n.ops[0], ast.LtE) and isinstance(n.ops[1], ast.Lt)):
            raise _No
        q, x["op"], x["value"] = n.comparators[0], "between", [_const(n.left), _const(n.comparators[1])]
    else:
        q, x["op"], x["value"] = n.left, names.get(type(n.ops[0])), None
    src = ast.unparse(q)
    for k, c in quantities().items():
        if ast.unparse(ast.parse(c["expr"], mode="eval").body) == src and (c.get("per") == "hearth") == ("scope" in x):
            x["q"] = k
            break
    else:
        raise _No
    if x["value"] is None:
        x["value"] = _read(n.comparators[0], c)
    if (x["op"] in ("eq", "ne")) != bool(c.get("values")) or (x.get("hold_s") and not can_hold(k)):
        raise _No
    return x


def _const(n):
    try:
        return ast.literal_eval(n)
    except ValueError:
        raise _No from None


def _read(n, c: dict):
    off = 0
    if isinstance(n, ast.BinOp) and isinstance(n.op, (ast.Add, ast.Sub)):
        off, n = _const(n.right) * (1 if isinstance(n.op, ast.Add) else -1), n.left
    if isinstance(n, ast.Call):
        for name, a in (c.get("limits") or {}).items():
            if ast.unparse(n) == _limit(a):
                return {"limit": name, "offset": off}
        raise _No
    if off:
        raise _No
    return _const(n)


# ------------------------------------------------------------------ 条件组 ⇄ 文字
def _dur(s: float) -> str:
    return f"{s / 60:g} 分钟" if s >= 60 and s % 30 == 0 else f"{s:g} 秒"


def leaf_text(x: dict) -> str:
    q, v = quantities()[x["q"]], x["value"]
    u = q.get("unit") or ""
    u = u if u in ("", "%") else f" {u}"
    if q.get("values"):
        return f"{q['label']}{'不是' if x['op'] == 'ne' else ''}{v}" if re.match(r"[一-鿿]", str(v)) else f"{q['label']}{'不是' if x['op'] == 'ne' else '为'} {v}"
    if x["op"] == "between":
        s = f"{q['label']} {_g(v[0])}～{_g(v[1])}{u}"
    elif isinstance(v, dict):
        o = v["offset"]
        s = f"{q['label']} {OPS[x['op']][1]} {v['limit']}" + (f"{'+' if o > 0 else '-'}{_g(abs(o))}{u}" if o else "")
    else:
        s = f"{q['label']} {OPS[x['op']][1]} {_g(v)}{u}"
    return (SCOPE[x["scope"]] + (" " if s[0].isascii() else "") if "scope" in x else "") + s + (f" 持续 {_dur(x['hold_s'])}" if x.get("hold_s") else "")


def text(t) -> str:
    if not t:
        return "不限工况"
    if not is_group(t):
        return leaf_text(t)
    return ("、" if t["join"] == "and" else " 或 ").join(f"（{text(i)}）" if is_group(i) else text(i) for i in t["items"])


def head(t, end: str = "：") -> str:
    s = text(t)
    return s + ("" if re.search(r"[一-鿿）]$", s) else " ") + "时" + end


_HEAD = re.compile(r"(?<!同)时(?=[：:，,。]|每|先|升|单|再|约|提|加)")


_ACT = re.compile(r"提量|提高|增加|降低|减量|跟进|跟燃料|加燃料|补燃料|升\s*COT|微调|调风门|调整|先|再|等待")


def split_head(s: str) -> tuple[str, str]:
    """总结 → （情况部分，操作部分）。“……时，某条件：操作”“某条件，某条件：操作”里的条件都归情况部分。"""
    m = _HEAD.search(s)
    c = re.search(r"[：:]", s)
    if not m or (c and c.start() < m.start()):
        return (s[:c.start()], s[c.end():].strip()) if c and not _ACT.search(s[:c.start()]) else \
            (s[:m.start()], s[m.end():].lstrip("：:，, ")) if m else ("", s)
    head, rest = s[:m.start()], s[m.end():]
    if c and c.start() >= m.end() and not _ACT.search(s[m.end():c.start()]):      # “时”与冒号之间还有条件
        more = s[m.end():c.start()].strip("，,、 ")
        return (f"{head}、{more}" if more else head), s[c.end():].lstrip("：:，, ")
    while (n := re.match(r"\s*[，,、]\s*([^，,、。；;：:]+)(?=[，,、])", rest)) and _leaf(n[1].strip()):      # 没有冒号：逐段看是不是条件
        head, rest = f"{head}、{n[1].strip()}", rest[n.end():]
    return head, rest.lstrip("：:，, ")


def stray(s: str) -> list[str]:
    """操作部分里写成条件样子的片段。"""
    return [x.strip() for x in re.split(r"[，,。；;、]", s) if x.strip() and _leaf(x.strip())]


def parse(s: str) -> tuple[dict | None, list[str]]:
    """情况部分的文字 → 条件组；看不懂的片段原样返回，不猜。“、且，”是同时满足，“或”是满足任一，括号分组。"""
    toks = [x for x in re.split(r"([（）()]|，?并且|，?且|、|，|,|或者|或)", s) if x and x.strip()]
    bad: list[str] = []
    pos = 0

    def peek():
        return toks[pos] if pos < len(toks) else None

    def level(ops, sub, join):
        nonlocal pos
        items = [sub()]
        while peek() is not None and peek().strip("，") in ops:
            pos += 1
            items.append(sub())
        return {"join": join, "items": [i for i in items if i]}

    def atom():
        nonlocal pos
        k = peek()
        if k is None or k in "）)":
            return None
        pos += 1
        if k in "（(":
            t = either()
            if peek() in ("）", ")"):
                pos += 1
            return t
        if re.fullmatch(r"\s*不限(工况|热值|负荷)?\s*", k):
            return None
        x = _leaf(k.strip())
        if x is None:
            bad.append(k.strip())
        return x

    def every():
        return level(("且", "并且", "、", "", ","), atom, "and")

    def either():
        return level(("或", "或者"), every, "or")

    t = either()
    while pos < len(toks):                              # 多出来的右括号等
        pos += 1
        t = {"join": "and", "items": [t, either()]}
    return clean(t), bad


def _leaf(s: str):
    s = re.sub(r"^[当在]\s*", "", s)
    x: dict = {}
    m = re.search(r"\s*持续\s*(\d+(?:\.\d+)?)\s*(秒|s|分钟|min)$", s)
    if m:
        x["hold_s"] = float(m[1]) * (60 if m[2] in ("分钟", "min") else 1)
        s = s[:m.start()]
    for k, w in SCOPE.items():
        if s.startswith(w):
            x["scope"], s = k, s[len(w):].lstrip("的 ")
    for k, q in sorted(quantities().items(), key=lambda i: -len(i[1]["label"])):
        if not s.replace(" ", "").startswith(q["label"].replace(" ", "")):
            continue
        rest = re.sub(r"^" + r"\s*".join(map(re.escape, q["label"].replace(" ", ""))), "", s).strip()
        x["q"] = k
        rest = re.sub(r"^(幅度|范围)(?=\W|在|小|大|不|低|高|超)", "", rest).strip()
        if q.get("values"):
            m = re.fullmatch(r"(不是|不为|为|是)?\s*偏?(" + "|".join(sorted(map(re.escape, q["values"]), key=len, reverse=True)) + ")", rest)
            if m:
                return {**x, "op": "ne" if (m[1] or "").startswith("不") else "eq", "value": m[2]}
            continue
        n = r"(-?\d+(?:\.\d+)?)"
        u = r"\s*(?:" + ("℃|°C|度" if q.get("unit") == "℃" else re.escape(q.get("unit") or "")) + r")?"
        if m := re.fullmatch(rf"(?:在|为|介于)?\s*{n}{u}\s*[～~–—至到-]\s*{n}{u}", rest):
            return {**x, "op": "between", "value": [float(m[1]), float(m[2])]}
        if m := re.fullmatch(rf"(?:在|为)?\s*{n}{u}\s*(之内|以内|内|以下|之下|以上|之上)", rest):
            return {**x, "op": "ge" if m[2].endswith("上") else "le", "value": float(m[1])}
        w = {"不低于": "ge", "大于等于": "ge", "≥": "ge", ">=": "ge", "不高于": "le", "不超过": "le", "小于等于": "le", "≤": "le", "<=": "le",
             "大于": "gt", "高于": "gt", "超过": "gt", ">": "gt", "小于": "lt", "低于": "lt", "<": "lt"}
        lim = "|".join(map(re.escape, q.get("limits") or {})) or r"(?!)"
        if m := re.fullmatch(rf"({'|'.join(w)})\s*(?:{n}|({lim})(?:\s*([+-])\s*(\d+(?:\.\d+)?))?){u}", rest):
            v = float(m[2]) if m[2] else {"limit": m[3], "offset": float(m[5] or 0) * (-1 if m[4] == "-" else 1)}
            return {**x, "op": w[m[1]], "value": v}
    return None


def hv_of(t) -> str:
    """经验卡片上的热值标签。"""
    v = [x["value"] for x in leaves(t) if x["q"] == "hv_level" and x["op"] == "eq"]
    return "/".join(dict.fromkeys(v)) or "不分"


def check_expr(onto: Ontology, e: str) -> None:
    """手写表达式：语法、函数、名字都要认得，否则在线时会一直不成立而没有提示。"""
    eng = Engine(onto)
    tags = {k: next(iter(q["values"])) for k, q in quantities().items() if q.get("values")}
    ctx = tags | {"hv_level": "正常", "hv_value": 1.0, "load_pct": 50.0, "round_index": 1,
                  "proposed": {"feed_step": 1.0, "fuel_ratio": 1.0, "fuel_delay_s": 0.0}}
    try:
        for n in ast.walk(eng.compile(e)):              # 逐段求值：and / or 短路时后面的错误也要查出来
            if isinstance(n, (ast.Compare, ast.Attribute, ast.Name)) and not (isinstance(n, ast.Name) and n.id in eng.FUNCS):
                eng._ev(n, {"binding": {"h": eng.hearths[0]}, "site": "", "extra": ctx})
    except SyntaxError:
        raise ValueError("条件表达式写法不对") from None
    except (ExprError, KeyError, TypeError, AttributeError) as x:
        raise ValueError(f"条件表达式有误：{x}") from None


# ------------------------------------------------------------------ 历史轮：开始前那一刻的情况
def context(r: dict) -> dict:
    keep = {k for k, q in quantities().items() if q.get("values")}
    return {**{k: r[k] for k in keep if r.get(k) is not None}, "hv_level": r["hv_level"], "hv_value": r["hv"],
            "load_pct": r["load_start"] or 0.0, "round_index": r["no"],
            "proposed": {"feed_step": r["feed_up"], "fuel_ratio": r["fuel_ratio"], "fuel_delay_s": r["fuel_delay_s"]}}


class Primer:
    """把某一轮开始前的历史数据装进引擎，使信号类条件可以求值。同一批次的时序只读一次。"""

    def __init__(self, eng: Engine, exprs: list[str] | None = None):
        self.e, self.fixed, self.wide = eng, exprs, {}
        self.by_block: dict[str, list[str]] = {}

    def _exprs(self, blk: str) -> list[str]:
        if self.fixed is not None:
            return self.fixed
        if blk not in self.by_block:
            o = self.e.o
            self.by_block[blk] = [x for i in o.inn(f"SFC:{blk}", "bound_to") if o[i].type in ("Experience", "RiskPattern")
                                  for x in (o[i].attrs.get("conditions") or o[i].attrs.get("trigger"), *(o[i].attrs.get("auxiliary") or [])) if x]
        return self.by_block[blk]

    def at(self, r: dict) -> None:
        ex = self._exprs(r["block"])
        tags = sorted(set().union(*(self.e.expr_tags(x, tuple(context(r))) for x in ex)))
        if not tags:
            return
        key = (r["batch"], tuple(tags))
        if key not in self.wide:
            self.wide = {k: v for k, v in self.wide.items() if k[0] == r["batch"]}      # 只留当前批次
            self.wide[key] = read_wide(r["batch"], tags)
        w = self.wide[key]
        end = pd.Timestamp(r["start_ts"]) - pd.Timedelta(seconds=1)                     # 本轮动作之前
        w = w.loc[end - pd.Timedelta(seconds=max(map(_span, ex), default=0)):end]
        self.e.prime({t: w[t].to_numpy(dtype=float) for t in tags if t in w}, ex)


def _span(e: str) -> int:
    """求值需要多长的历史：最长的 hold + 最长的变化率窗口。"""
    s = {"hold": 0.0, "slope": 0.0, "std": 0.0, "swing": 0.0}
    for n in ast.walk(ast.parse(e, mode="eval")):
        if isinstance(n, ast.Call) and getattr(n.func, "id", "") in s and isinstance(n.args[-1], ast.Constant):
            s[n.func.id] = max(s[n.func.id], float(n.args[-1].value))
    return int(s["hold"] + max(s["slope"], s["std"], s["swing"])) + 5


def _values(eng: Engine, q: dict, ctx: dict) -> list:
    """判定量的当前值：炉膛量给 A、B 两个。"""
    out = []
    for h in eng.hearths if q.get("per") == "hearth" else [None]:
        try:
            v = eng._val(eng.eval(q["expr"], {"h": h} if h else {}, extra=ctx))
        except (ExprError, KeyError, TypeError):
            v = None
        if isinstance(v, (float, int, np.number)) and not isinstance(v, bool):
            v = None if np.isnan(v) else float(f"{float(v):.4g}")
        out.append(v)
    return out


def _holds(t, res: dict) -> bool:
    if is_group(t):
        return (all if t["join"] == "and" else any)(_holds(i, res) for i in t["items"])
    return res[id(t)]


def trial(onto: Ontology, rounds: list[dict], t: dict | None, raw: str | None = None, seg: int | None = None) -> dict:
    """在这些历史轮上逐条判定。seg 为当前查看的一轮，给出每个条件的实际值与是否满足。"""
    eng = Engine(onto)
    ls = leaves(t)
    ex = [leaf_expr(x) for x in ls] if t else [raw] if raw else []
    qs = [quantities()[x["q"]] for x in ls]
    pr = Primer(eng, ex + [("both(%s > 0)" if q.get("per") else "%s > 0") % q["expr"] for q in qs if not q.get("values")])
    out, me = [], None
    for r in rounds:
        ctx = context(r)
        pr.at(r)
        ok = []
        for e in ex:
            try:
                v = eng.eval(e, extra=ctx)
                ok.append(bool(v.ok if isinstance(v, Held) else eng._val(v) if isinstance(v, Sig) else v))
            except (ExprError, KeyError, TypeError):
                ok.append(False)
        hit = _holds(t, {id(x): o for x, o in zip(ls, ok)}) if t else all(ok)
        out.append({"batch": r["batch"], "no": r["no"], "hit": hit})
        if r["segment_id"] == seg:
            me = {"hit": hit, "leaves": [{"ok": o, "values": _values(eng, q, ctx)} for o, q in zip(ok, qs)]}
    return {"rounds": out, "self": me}


_snap: dict = {}
_mu = threading.Lock()                # 页面会同时来几个请求：同一份统计只算一次


def snapshot(onto: Ontology, rounds: list[dict], key, blk: str, seg: int | None, use: set[str]) -> dict:
    """各判定量：同一阶段参考轮开始前的范围（供填阈值时参考）；给了 seg 时带上该轮的值。"""
    with _mu:
        rows = _rows(onto, rounds, key, blk)
    good = [rows[r["segment_id"]] for r in rounds if r["block"] == blk and r["usage"] in use]
    out = {}
    for k in (k for k, q in quantities().items() if not q.get("risk")):
        num = [v for g in good for v in g[k] if isinstance(v, (int, float))]
        out[k] = {"values": rows[seg][k] if seg in rows else None, "ref": [min(num), max(num)] if num else None}
    return out


def _rows(onto: Ontology, rounds: list[dict], key, blk: str) -> dict:
    if _snap.get("key") != key:
        _snap.clear()
        _snap["key"] = key
    if blk not in _snap:
        eng = Engine(onto)
        qs = {k: q for k, q in quantities().items() if not q.get("risk")}
        pr = Primer(eng, [("both(%s > 0)" if q.get("per") else "%s > 0") % q["expr"] for q in qs.values() if not q.get("values")])
        rows = {}
        for r in rounds:
            if r["block"] == blk:
                pr.at(r)
                rows[r["segment_id"]] = {k: _values(eng, q, context(r)) for k, q in qs.items()}
        _snap[blk] = rows
    return _snap[blk]
