"""判据表达式 → 中文说明（只用于显示）。数值取自表达式本身，改了本体，说明随之改变。

认不得的写法返回 None，由页面改为提示到本体浏览查看原文，不猜。
"""
from __future__ import annotations

import ast
import operator
import re

from .model import Ontology

_CMP = {ast.Lt: "小于", ast.LtE: "不高于", ast.Gt: "大于", ast.GtE: "不低于", ast.Eq: "等于"}
_BIN = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv}


def _space(s: str) -> str:
    """中文与字母、数字之间留一个空格；百分号紧跟数字。"""
    s = re.sub(r"(?<=[\u4e00-\u9fff])(?=[A-Za-z0-9])|(?<=[A-Za-z0-9])(?=[\u4e00-\u9fff])", " ", s)
    return s.replace(" %", "%")


class _Unknown(Exception):
    pass


class Explainer:
    def __init__(self, onto: Ontology, ui: dict, quantities: dict):
        self.o, self.ui = onto, ui
        self.q = {q["expr"]: q for q in quantities.values() if "(" not in q["expr"]}
        self.units = {s.attrs["role"]: s.attrs.get("unit") or "" for s in onto.by_type("Signal")}

    def text(self, expr: str | None) -> str | None:
        """一句话。"""
        p = self.parts(expr)
        return None if p is None else (f"{p['head']}：" if p["head"] else "") + "；".join(p["items"])

    def parts(self, expr: str | None) -> dict | None:
        """{"head": 对谁、保持多久, "items": [逐条条件]}。"""
        if not expr:
            return None
        try:
            head, n = [], ast.parse(expr.strip(), mode="eval").body
            while isinstance(n, ast.Call) and n.func.id in ("both", "hold"):      # 最外层的“两炉膛”“持续”提到前面
                head.append("两炉膛均满足" if n.func.id == "both" else f"连续保持 {self._num(n.args[1]):g} 秒")
                n = n.args[0]
            items = n.values if isinstance(n, ast.BoolOp) and isinstance(n.op, ast.And) else [n]
            return {"head": "，并".join(head), "items": [_space(self._cond(x)) for x in items]}
        except (_Unknown, SyntaxError, AttributeError, IndexError, KeyError, TypeError):
            return None

    # ---------------------------------------------------------------- 条件
    def _cond(self, n) -> str:
        if isinstance(n, ast.BoolOp):
            return ("，且" if isinstance(n.op, ast.And) else "，或").join(self._cond(v) for v in n.values)
        if isinstance(n, ast.Name) and n.id == "steady":
            return "达到稳态"
        if isinstance(n, ast.Call):
            f = n.func.id
            if f == "both":
                return "两炉膛" + self._cond(n.args[0])
            if f == "all":
                return "所有" + self._cond(n.args[0])
            if f == "hold":
                return f"{self._cond(n.args[0])}，并连续保持 {self._num(n.args[1]):g} 秒"
            if f == "next_leading_detected":
                return "已出现下一阶段的主导动作"
            if f == "confirmed":
                c = next((s.attrs["confirm"] for s in self.o.by_type("Step") if (s.attrs.get("confirm") or {}).get("id") == n.args[0].value), None)
                if c:
                    return f"已人工确认“{c['text']}”"
        if isinstance(n, ast.Compare) and len(n.ops) == 1:
            return self._compare(n.left, type(n.ops[0]), self._num(n.comparators[0]))
        raise _Unknown

    def _compare(self, left, op, x: float) -> str:
        word = _CMP[op]
        absolute = isinstance(left, ast.Call) and left.func.id == "abs"
        if absolute:
            left = left.args[0]
        if isinstance(left, ast.BinOp) and isinstance(left.op, ast.Sub):
            a, b = left.left, left.right
            if absolute:                                                         # abs(x - 数)
                name, unit, _ = self._term(a)
                return f"{name}与 {self._num(b):g}{unit} 相差{word} {x:g}{unit}"
            if isinstance(a, ast.Call) and isinstance(b, ast.Call) and (a.func.id, b.func.id) == ("max", "min") and ast.dump(a.args[0]) == ast.dump(b.args[0]):
                name, unit, _ = self._term(a.args[0])
                return f"{name}之间最大相差{word} {x:g}{unit}"
            raise _Unknown
        name, unit, role = self._term(left)
        opts = dict(self.ui["role_options"].get(role, [])) if op is ast.Eq else {}
        if opts:
            return f"{name}为“{opts[int(x)]}”"
        return f"{name}{'的绝对值' if absolute else ''}{word} {x:g}{unit}"

    # ---------------------------------------------------------------- 量
    def _term(self, n) -> tuple[str, str, str | None]:
        """（名称, 带空格的单位, 信号角色）"""
        if isinstance(n, ast.Call):
            f = n.func.id
            if f == "v":
                return self._term(n.args[0])
            if f in ("slope", "std"):
                name, unit, _ = self._term(n.args[0])
                w = f"{self._num(n.args[1]):g} 秒"
                return (f"{name}变化率（取 {w}）", f" {unit.strip()}/min", None) if f == "slope" else (f"{name}波动（{w}标准差）", unit, None)
            raise _Unknown
        path = ast.unparse(n)
        role = path.split(".")[-1]
        q = self.q.get(path)
        name = q["label"] if q else self.ui["role_names"].get(role)
        if not name:
            raise _Unknown
        unit = (q.get("unit") if q else self.units.get(role)) or ""
        return name, f" {unit}" if unit else "", role

    def _num(self, n) -> float:
        if isinstance(n, ast.Name) and f"PARAM:{n.id}" in self.o.objects:
            return float(self.o[f"PARAM:{n.id}"].attrs["value"])
        if isinstance(n, ast.BinOp) and type(n.op) in _BIN:
            return _BIN[type(n.op)](self._num(n.left), self._num(n.right))
        try:
            return float(ast.literal_eval(n))
        except (ValueError, TypeError) as e:
            raise _Unknown from e
