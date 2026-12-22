"""Safe expression engine over the ontology (开发说明 §7.1).

Expressions are a whitelisted subset of Python, parsed once with ``ast`` and
interpreted node by node: no ``eval``, no arbitrary attribute access or call.
Navigation (``h.feed_pv``, ``furnace.hearths.coils.coil_ds``,
``FeedHeader.pressure``, derived names, params) resolves through the ontology
into series keys; functions read the current value or recent history.

The same Engine is used offline (replaying history second by second) and
online (one tick per simulated second): stateful functions such as ``hold``
keep their state per call site and per hearth binding across ticks.
"""
from __future__ import annotations

import ast
import math
from dataclasses import dataclass
from typing import Any, Callable

import numpy as np

from ..ontology.model import Ontology
from ..ontology.refs import parse


class ExprError(Exception):
    pass


# --------------------------------------------------------------------------- series
class Series:
    """Append-only numeric series with O(1) access to the last n samples."""

    __slots__ = ("buf", "n")

    def __init__(self, cap: int = 4096):
        self.buf = np.full(cap, np.nan)
        self.n = 0

    def append(self, x: float) -> None:
        if self.n == len(self.buf):
            if self.n >= 2 * 3600:                    # 只保留最近的数据即可
                keep = 1800
                self.buf[:keep] = self.buf[self.n - keep:self.n]
                self.n = keep
            else:
                self.buf = np.concatenate([self.buf, np.full(len(self.buf), np.nan)])
        self.buf[self.n] = x
        self.n += 1

    def last(self, k: int) -> np.ndarray | None:
        return self.buf[self.n - k:self.n] if self.n >= k else None


def _slope_per_min(y: np.ndarray) -> float:
    n = len(y)
    x = np.arange(n, dtype=float) - (n - 1) / 2
    return float((x * (y - y.mean())).sum() / (x * x).sum() * 60.0)


# --------------------------------------------------------------------------- values
@dataclass
class Sig:
    """A reference to one or more series (signals or derived quantities)."""
    keys: list[str]
    scalar: bool


@dataclass
class Held:
    """Truth value that also carries the moment the underlying condition started (§7.2 since)."""
    ok: bool
    since: float | None

    def __bool__(self) -> bool:
        return bool(self.ok)


@dataclass
class Nav:
    """Navigation node: a set of ontology objects (furnace / hearths / coils / shared)."""
    ids: list[str]


def _since(x: Any) -> float | None:
    return x.since if isinstance(x, Held) else None


def _truth(x: Any) -> bool:
    if isinstance(x, np.ndarray):
        return bool(np.all(x))
    return bool(x)


# --------------------------------------------------------------------------- engine
class Engine:
    FUNCS = {"v", "slope", "std", "hold", "since", "vote", "count_beyond", "both", "sum", "min", "max", "all",
             "any", "abs", "stage", "round_no", "stage_elapsed", "confirmed", "next_leading_detected", "others",
             "rel", "predict"}

    def __init__(self, onto: Ontology, furnace_id: str | None = None, time_scale: float = 1.0, profile=None):
        self.o = onto
        # 参数组的时间比例（config/profiles.yaml）：hold 秒数、slope / std 时间窗 × time_scale，
        # slope（每分钟变化率）× time_scale 折回标准时间，阈值仍按本体原值比较。离线识别恒为 1。
        self.profile = profile
        self.time_scale = float(profile.time_scale if profile else time_scale)
        self.fid = furnace_id or onto.meta.get("main_furnace") or onto.furnaces()[0].id
        self.hearths = onto.hearths(self.fid)
        self.t = 0.0
        self.series: dict[str, Series] = {}
        self.cur: dict[str, Any] = {}
        self.state: dict[tuple, Any] = {}
        self.runtime: dict[str, Any] = {"confirmed": {}, "next_leading": None, "stage": None, "round_no": 0,
                                        "stage_start": None}
        self.params = {o.name: o.attrs["value"] for o in onto.by_type("Param")}
        self.derived = {o.name: o for o in onto.by_type("Derived")}
        self._compiled: dict[str, ast.Expression] = {}
        # 判据：派生量 → 稳态 → 其余（稳态被其他判据引用）
        self.criteria = list(onto.by_type("Criterion"))
        self.criteria.sort(key=lambda c: 0 if c.id == "CRIT:steady" else 1)
        self.results: dict[str, Held] = {}
        self.pending: dict[str, float] = {}          # 判据条件已成立、hold 未满：条件开始成立的时刻
        self.needed_tags = sorted(self._needed_tags())
        # 数据坏值 / 断数（概要设计 v0.3 表 3-6）：受影响的判据降级为“需人工确认”
        self.crit_tags = {c.id: self.map_tags(self.o.signals_closure([c.id])) for c in self.criteria}
        self.bad: dict[str, str] = {}                # 位号 → 坏值 / 断数
        self.degraded: dict[str, list[str]] = {}     # 判据 → 引起降级的位号
        self.manual_ok: dict[str, float] = {}        # 判据 → 人工确认时刻

    # ------------------------------------------------------------- compile
    def compile(self, expr: str) -> ast.Expression:
        tree = self._compiled.get(expr)
        if tree is None:
            tree = parse(expr)
            self._check(tree)
            self._compiled[expr] = tree
        return tree

    def _check(self, tree: ast.AST) -> None:
        allowed = (ast.Expression, ast.BoolOp, ast.BinOp, ast.UnaryOp, ast.Compare, ast.IfExp, ast.Call,
                   ast.Name, ast.Attribute, ast.Constant, ast.Load, ast.List, ast.Tuple, ast.And, ast.Or,
                   ast.Not, ast.USub, ast.UAdd, ast.Add, ast.Sub, ast.Mult, ast.Div, ast.Lt, ast.LtE, ast.Gt,
                   ast.GtE, ast.Eq, ast.NotEq)
        for node in ast.walk(tree):
            if not isinstance(node, allowed):
                raise ExprError(f"表达式中不允许 {type(node).__name__}")
            if isinstance(node, ast.Call) and (not isinstance(node.func, ast.Name) or node.func.id not in self.FUNCS):
                raise ExprError(f"不允许的函数调用 {ast.dump(node.func)}")
            if isinstance(node, ast.Attribute) and node.attr.startswith("_"):
                raise ExprError("不允许访问下划线属性")

    def _needed_tags(self) -> set[str]:
        ids = [c.id for c in self.criteria] + [d.id for d in self.derived.values()]
        return self.map_tags(self.o.signals_closure(ids))

    def map_tags(self, sigs) -> set[str]:
        """本体关系推出的信号（按主炉）→ 本引擎所导航的炉的信号。"""
        base = set(sigs)
        main = self.o.meta.get("main_furnace")
        if not main or main == self.fid:
            return base
        # 本体的 uses 关系按主炉解析；导航另一台炉时，把主炉设备上的信号换成本炉同一设备、同一角色的信号
        out = set()
        for s in base:
            devs = self.o.out(s, "measures")
            mine = [d for d in devs if d == main or d.startswith(main + "/")]
            if not mine:
                out.add(s)
                continue
            role = self.o[s].attrs.get("role")
            for d in mine:
                d2 = self.fid + d[len(main):]
                if d2 in self.o.objects and role in self.o[d2].attrs.get("roles", {}):
                    tags = self.o.role(d2, role)
                    out.update(tags if isinstance(tags, list) else [tags])
        return out

    # ---------------------------------------------------------------- tick
    def tick(self, t: float, values: dict[str, float]) -> dict[str, Held]:
        """Feed one second of data, update derived quantities, evaluate all criteria."""
        self.t = t
        for tag in self.needed_tags:
            x = values.get(tag, np.nan)
            self.cur[tag] = x
            self._push(tag, x)
        for name, d in self.derived.items():
            for scope in self._derived_scopes(d):
                key = f"DER:{name}@{scope}"
                try:
                    x = self.eval(d.attrs["expr"], {"h": scope} if d.attrs.get("scope") == "hearth" else {},
                                  site=key)
                except ZeroDivisionError:
                    x = np.nan
                x = x.ok if isinstance(x, Held) else x
                self.cur[key] = x
                if isinstance(x, (int, float, np.floating)):
                    self._push(key, float(x))
        res = {}
        for c in self.criteria:
            r = self.eval(c.attrs["expr"], {}, site=c.id)
            ok = _truth(r)
            prev = self.results.get(c.id)
            since = _since(r)
            if ok and since is None:                         # 无 hold 的判据：取本次连续成立的起点
                since = prev.since if (prev and prev.ok and prev.since is not None) else t
            hit = self._unusable(self.crit_tags.get(c.id, ())) if self.bad else []
            if hit:                                          # 降级：不自动判定，等人工确认
                self.degraded[c.id] = hit
                tm = self.manual_ok.get(c.id)
                ok, since = (True, tm) if tm is not None else (False, None)
            else:
                self.degraded.pop(c.id, None)
                self.manual_ok.pop(c.id, None)
            res[c.id] = Held(ok, since if ok else None)
            self.results[c.id] = res[c.id]
            if not ok and since is not None:                 # hold 中：条件已成立、保持时间未到
                self.pending[c.id] = since
            else:
                self.pending.pop(c.id, None)
        return res

    def _unusable(self, tags) -> list[str]:
        """判据用到的坏值 / 断数位号中，无法由冗余测点替代的那些（三取二只坏一路仍可判定）。"""
        out = []
        for t in tags:
            if t not in self.bad:
                continue
            red = self.o[t].attrs.get("redundancy") if t in self.o.objects else None
            if red and sum(1 for r in red if r not in self.bad) >= 2:
                continue
            out.append(t)
        return sorted(out)

    def hold_progress(self, cid: str) -> tuple[float, float]:
        """判据中 hold(...) 的进度：(已连续成立秒数，取各绑定最小值；要求秒数)。用于“已稳定 xx/90 s”。"""
        c = self.o.get(cid)
        if c is None:
            return 0.0, 0.0
        tree = self.compile(c.attrs["expr"])
        best = None
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") == "hold":
                need = float(self._val(self._ev(node.args[1], {"binding": {}, "site": cid, "extra": {}}))) * self.time_scale
                sinces = [v for k, v in self.state.items() if k[0] == cid and k[1] == id(node)]
                n_bind = len(self.hearths) if any(k[0] == cid and k[1] == id(node) and k[2] for k in self.state) else 1
                el = [self.t - v if v is not None else 0.0 for v in sinces]
                el += [0.0] * max(0, n_bind - len(el))
                cur = min(el) if el else 0.0
                if best is None or cur < best[0]:
                    best = (cur, need)
        return best or (0.0, 0.0)

    def _derived_scopes(self, d) -> list[str]:
        sc = d.attrs.get("scope")
        return self.hearths if sc == "hearth" else [self.fid]

    def _push(self, key: str, x: float) -> None:
        s = self.series.get(key)
        if s is None:
            s = self.series[key] = Series()
        s.append(x)

    # ---------------------------------------------------------------- eval
    def eval(self, expr: str, binding: dict[str, str] | None = None, site: str = "", extra: dict | None = None) -> Any:
        tree = self.compile(expr)
        ctx = {"binding": dict(binding or {}), "site": site, "extra": extra or {}}
        return self._ev(tree.body, ctx)

    def _ev(self, n: ast.AST, ctx: dict) -> Any:
        m = getattr(self, f"_ev_{type(n).__name__}", None)
        if m is None:
            raise ExprError(f"不支持的语法 {type(n).__name__}")
        return m(n, ctx)

    def _ev_Constant(self, n, ctx):
        return n.value

    def _ev_List(self, n, ctx):
        return [self._val(self._ev(e, ctx)) for e in n.elts]

    _ev_Tuple = _ev_List

    def _ev_Name(self, n, ctx):
        name = n.id
        b = ctx["binding"]
        if name in ("True", "False", "None"):
            return {"True": True, "False": False, "None": None}[name]
        if name in ctx["extra"]:
            return ctx["extra"][name]
        if name == "h":
            if "h" not in b:
                raise ExprError("h 只能在 both(...) 内或派生量（炉膛范围）中使用")
            return Nav([b["h"]])
        if name == "k":
            if "k" not in b:
                raise ExprError("k 只能在 for_each 约束中使用")
            return Nav([b["k"]])
        if name == "c":
            return Nav([c for h in self.hearths for c in self.o.coils(h)])
        if name == "furnace":
            return Nav([self.fid])
        if name in self.derived:
            d = self.derived[name]
            scope = b.get("h") if d.attrs.get("scope") == "hearth" else self.fid
            return Sig([f"DER:{name}@{scope}"], True)
        if name in self.params:
            return self.params[name]
        if name == "steady":
            r = self.results.get("CRIT:steady")
            return r if r is not None else Held(False, None)
        obj = self.o.get(name)
        if obj is not None and obj.type == "SharedSystem":
            return Nav([name])
        raise ExprError(f"未定义的名字 {name}")

    def _ev_Attribute(self, n, ctx):
        base = self._ev(n.value, ctx)
        attr = n.attr
        if isinstance(base, dict):                 # 上下文记录（如 proposed.feed_step），只读字典
            if attr not in base:
                raise ExprError(f"上下文中没有 {attr}")
            return base[attr]
        if not isinstance(base, Nav):
            raise ExprError(f"不能对 {type(base).__name__} 取属性 {attr}")
        o = self.o
        if attr == "hearths":
            return Nav([h for f in base.ids for h in o.hearths(f)])
        if attr == "coils":
            return Nav([c for h in base.ids for c in o.coils(h)])
        if attr == "design_feed":
            return sum(o[f].attrs["design_feed"] for f in base.ids)
        if attr in self.derived:
            return Sig([f"DER:{attr}@{i}" for i in base.ids], len(base.ids) == 1)
        keys: list[str] = []
        scalar = True
        for i in base.ids:
            tags = o.role(i, attr)
            if isinstance(tags, list):
                keys.extend(tags)
                scalar = False
            else:
                keys.append(tags)
        return Sig(keys, scalar and len(base.ids) == 1)

    def _val(self, x: Any) -> Any:
        """Sig → current value(s); Held → bool; others unchanged."""
        if isinstance(x, Sig):
            vals = [self.cur.get(k, np.nan) for k in x.keys]
            return vals[0] if x.scalar else np.array(vals, dtype=float)
        if isinstance(x, Held):
            return x.ok
        return x

    def _ev_UnaryOp(self, n, ctx):
        x = self._ev(n.operand, ctx)
        if isinstance(n.op, ast.Not):
            return not _truth(self._val(x))
        x = self._val(x)
        return -x if isinstance(n.op, ast.USub) else +x

    def _ev_BinOp(self, n, ctx):
        a, b = self._val(self._ev(n.left, ctx)), self._val(self._ev(n.right, ctx))
        op = n.op
        if isinstance(op, ast.Add):
            return a + b
        if isinstance(op, ast.Sub):
            return a - b
        if isinstance(op, ast.Mult):
            return a * b
        if isinstance(op, ast.Div):
            if np.isscalar(b) and b == 0:
                raise ZeroDivisionError
            return a / b
        raise ExprError("不支持的运算")

    def _ev_Compare(self, n, ctx):
        left = self._val(self._ev(n.left, ctx))
        result: Any = True
        for op, comp in zip(n.ops, n.comparators):
            right = self._val(self._ev(comp, ctx))
            if isinstance(left, str) or isinstance(right, str):
                r = {ast.Eq: left == right, ast.NotEq: left != right}.get(type(op))
                if r is None:
                    raise ExprError("字符串只能比较相等")
            else:
                with np.errstate(invalid="ignore"):
                    r = {ast.Lt: lambda: left < right, ast.LtE: lambda: left <= right,
                         ast.Gt: lambda: left > right, ast.GtE: lambda: left >= right,
                         ast.Eq: lambda: left == right, ast.NotEq: lambda: left != right}[type(op)]()
            result = r if result is True else np.logical_and(result, r)
            left = right
        return result

    def _ev_BoolOp(self, n, ctx):
        is_and = isinstance(n.op, ast.And)
        sinces = []
        for v in n.values:
            x = self._ev(v, ctx)
            t = _truth(self._val(x))
            if is_and and not t:
                return Held(False, None)
            if not is_and and t:
                return Held(True, _since(x))
            if _since(x) is not None:
                sinces.append(_since(x))
        if is_and:
            return Held(True, max(sinces) if sinces else None)
        return Held(False, None)

    def _ev_IfExp(self, n, ctx):
        return self._ev(n.body, ctx) if _truth(self._val(self._ev(n.test, ctx))) else self._ev(n.orelse, ctx)

    # ------------------------------------------------------------- functions
    def _ev_Call(self, n, ctx):
        name = n.func.id
        if name == "both":
            return self._both(n, ctx)
        if name == "hold":
            return self._hold(n, ctx)
        if name == "since":
            r = self._ev(n.args[0], ctx)
            return _since(r)
        args = [self._ev(a, ctx) for a in n.args]
        f: Callable = getattr(self, f"_f_{name}")
        return f(*args)

    def _site(self, n, ctx) -> tuple:
        return (ctx["site"], id(n), tuple(sorted(ctx["binding"].items())))

    def _both(self, n, ctx):
        """对 A、B 炉膛各求一次，都为真；since 取各炉膛 since 的最大值。"""
        sinces = []
        ok = True
        for h in self.hearths:
            sub = dict(ctx, binding={**ctx["binding"], "h": h})
            r = self._ev(n.args[0], sub)
            if not _truth(self._val(r)):
                ok = False
            if _since(r) is not None:
                sinces.append(_since(r))
        return Held(ok, (max(sinces) if sinces else None) if ok else None)

    def _hold(self, n, ctx):
        """hold(cond, s)：条件已连续成立 ≥ s 秒；since = 条件本次开始成立的时刻。"""
        cond = _truth(self._val(self._ev(n.args[0], ctx)))
        s = float(self._val(self._ev(n.args[1], ctx))) * self.time_scale
        key = self._site(n, ctx)
        if cond:
            since = self.state.get(key)
            if since is None:
                since = self.t
                self.state[key] = since
            return Held(self.t - since >= s, since)
        self.state[key] = None
        return Held(False, None)

    def _f_v(self, x):
        return self._val(x)

    def _hist(self, x, s) -> np.ndarray | None:
        if not isinstance(x, Sig) or not x.scalar:
            raise ExprError("slope/std 需要单个信号或派生量")
        ser = self.series.get(x.keys[0])
        if self.profile is not None:
            n = self.profile.window(float(s))
        else:
            n = int(round(float(s) * self.time_scale)) if self.time_scale != 1.0 else int(s)
        return ser.last(max(n, 5)) if ser else None

    def _f_slope(self, x, s):
        y = self._hist(x, s)
        if y is None or np.isnan(y).any():
            return math.nan
        return _slope_per_min(y) * self.time_scale

    def _f_std(self, x, s):
        y = self._hist(x, s)
        if y is None or np.isnan(y).any():
            return math.nan
        return float(np.std(y))

    def _f_vote(self, x, kind="low"):
        vals = np.sort(np.asarray(self._val(x), dtype=float))
        return float(vals[len(vals) // 2])                  # 三取二：取中值

    def _f_count_beyond(self, x, limit, op="le"):
        vals = np.asarray(self._val(x), dtype=float)
        return int(np.sum(vals <= limit if op == "le" else vals >= limit))

    def _f_sum(self, x):
        return float(np.sum(self._val(x)))

    def _f_min(self, *xs):
        return float(np.min(self._val(xs[0]))) if len(xs) == 1 else min(self._val(a) for a in xs)

    def _f_max(self, *xs):
        return float(np.max(self._val(xs[0]))) if len(xs) == 1 else max(self._val(a) for a in xs)

    def _f_all(self, x):
        return bool(np.all(self._val(x)))

    def _f_any(self, x):
        return bool(np.any(self._val(x)))

    def _f_abs(self, x):
        return np.abs(self._val(x))

    def _f_confirmed(self, cid):
        t = self.runtime["confirmed"].get(cid)
        return Held(t is not None, t)

    def _f_next_leading_detected(self):
        t = self.runtime["next_leading"]
        return Held(t is not None, t)

    def _f_stage(self):
        return self.runtime["stage"]

    def _f_round_no(self):
        return self.runtime["round_no"]

    def _f_stage_elapsed(self):
        s = self.runtime["stage_start"]
        return self.t - s if s is not None else 0.0

    def _f_others(self, x):
        return Nav(self.o.others(x.ids[0], self.fid))

    def _f_rel(self, x, rel):
        return Nav([d for i in x.ids for d in self.o.out(i, rel)])

    def _f_predict(self, *a):
        raise ExprError("predict() 在步骤 7 实现")
