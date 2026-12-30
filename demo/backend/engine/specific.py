"""适用条件的包含关系：B 成立时 A 必然成立、反过来不一定，则 B 比 A 更具体。

只做能证明的推断，比不出来（互不包含、写法认不得）就当作分不出高下，不猜。只看必要条件，
不看经验的已确认数值范围：样本少的经验范围天然窄，不能因此算更具体。
"""
from __future__ import annotations

import ast
import math
from dataclasses import dataclass
from functools import lru_cache

_LOWER, _UPPER = (ast.Gt, ast.GtE), (ast.Lt, ast.LtE)


@dataclass(frozen=True)
class Leaf:
    raw: str                                  # 原文；认不得的写法只有完全相同才算包含
    q: str | None = None                      # 判定量（波动类不含统计时长）
    lo: tuple[float, bool] = (-math.inf, True)     # 下限，是否含端点
    hi: tuple[float, bool] = (math.inf, True)
    eq: str | None = None                     # 取值是 / 不是
    ne: str | None = None
    scope: str = ""                           # both / any / 空（全炉）
    hold: float = 0.0
    window: float | None = None               # 波动类的统计时长


def implies(b: str | None, a: str | None, eng=None) -> bool:
    """b 成立时 a 必然成立（能证明才返回 True）。eng 用来取本体限值的数值。"""
    if not a:
        return True
    if not b:
        return False
    try:
        return _imp(_tree(b, eng), _tree(a, eng))
    except SyntaxError:
        return False


def narrower(b: str | None, a: str | None, eng=None) -> bool:
    return implies(b, a, eng) and not implies(a, b, eng)


def disjoint(b: str | None, a: str | None, eng=None) -> bool:
    """b 与 a 不可能同时成立（能证明才返回 True）。"""
    if not a or not b:
        return False
    try:
        return _apart(_tree(b, eng), _tree(a, eng))
    except SyntaxError:
        return False


# ------------------------------------------------------------------ 推断
def _apart(b, a) -> bool:
    for x, y in ((b, a), (a, b)):
        if isinstance(x, tuple) and x[0] == "or":
            return all(_apart(i, y) for i in x[1])
    for x, y in ((b, a), (a, b)):
        if isinstance(x, tuple):
            return any(_apart(i, y) for i in x[1])
    if b.q is None or b.q != a.q or b.window != a.window or "any" in (a.scope, b.scope) and "both" not in (a.scope, b.scope):
        return False                          # 两边都是“任一炉膛”时，可以各在一个炉膛成立
    if b.eq is not None or a.eq is not None:
        return b.eq is not None and (b.eq == a.ne or a.eq is not None and a.eq != b.eq) or a.eq is not None and a.eq == b.ne
    for lo, hi in ((b.lo, a.hi), (a.lo, b.hi)):
        if lo[0] > hi[0] or lo[0] == hi[0] and not (lo[1] and hi[1]):
            return True
    return False


def _imp(b, a) -> bool:
    if isinstance(a, tuple) and a[0] == "and":
        return all(_imp(b, x) for x in a[1])
    if isinstance(b, tuple) and b[0] == "or":
        return all(_imp(x, a) for x in b[1])
    if isinstance(a, tuple) and any(_imp(b, x) for x in a[1]):
        return True
    if isinstance(b, tuple):
        return any(_imp(x, a) for x in b[1])
    return isinstance(a, Leaf) and _leaf(b, a)


def _leaf(b: Leaf, a: Leaf) -> bool:
    if b.raw == a.raw:
        return True
    if b.q is None or b.q != a.q or b.hold < a.hold:
        return False
    if b.scope != a.scope and not (b.scope == "both" and a.scope == "any"):
        return False
    if a.eq is not None or a.ne is not None:
        return b.eq == a.eq if a.eq is not None else (b.eq is not None and b.eq != a.ne) or b.ne == a.ne
    if b.eq is not None or b.ne is not None:
        return False
    if b.window != a.window and not (a.lo[0] == -math.inf and b.window > a.window):
        return False                          # 较长时间内波动小，则其中较短时间内也小；其他情况推不出
    return (b.lo[0] > a.lo[0] or (b.lo[0] == a.lo[0] and (a.lo[1] or not b.lo[1]))) and \
        (b.hi[0] < a.hi[0] or (b.hi[0] == a.hi[0] and (a.hi[1] or not b.hi[1])))


# ------------------------------------------------------------------ 表达式 → 与 / 或 / 单条
@lru_cache(maxsize=1024)
def _parse(e: str) -> ast.AST:
    return ast.parse(e.strip(), mode="eval").body


def _tree(e: str, eng):
    return _node(_parse(e), eng)


def _node(n: ast.AST, eng):
    if isinstance(n, ast.BoolOp):
        return ("and" if isinstance(n.op, ast.And) else "or", [_node(v, eng) for v in n.values])
    raw, scope, hold = ast.unparse(n), "", 0.0
    if _call(n, "hold") and len(n.args) == 2 and isinstance(n.args[1], ast.Constant):
        hold, n = float(n.args[1].value), n.args[0]
    if _call(n, "both"):
        scope, n = "both", n.args[0]
    elif isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.Not) and _call(n.operand, "both") \
            and isinstance(n.operand.args[0], ast.UnaryOp) and isinstance(n.operand.args[0].op, ast.Not):
        scope, n = "any", n.operand.args[0].operand
    if not isinstance(n, ast.Compare):
        return Leaf(raw)
    try:
        return _compare(n, raw, scope, hold, eng)
    except (ValueError, TypeError, KeyError, AttributeError):
        return Leaf(raw)


def _call(n, name: str) -> bool:
    return isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == name


def _compare(n: ast.Compare, raw: str, scope: str, hold: float, eng):
    lo, hi = (-math.inf, True), (math.inf, True)
    if len(n.ops) == 2:
        if not all(isinstance(o, _UPPER) for o in n.ops):
            return Leaf(raw)
        q = n.comparators[0]
        lo = (_num(n.left, eng), isinstance(n.ops[0], ast.LtE))
        hi = (_num(n.comparators[1], eng), isinstance(n.ops[1], ast.LtE))
    elif len(n.ops) == 1:
        q, op, v = n.left, n.ops[0], n.comparators[0]
        if isinstance(op, (ast.Eq, ast.NotEq)):
            if not (isinstance(v, ast.Constant) and isinstance(v.value, str)):
                return Leaf(raw)
            return Leaf(raw, ast.unparse(q), scope=scope, hold=hold, **{"eq" if isinstance(op, ast.Eq) else "ne": v.value})
        if isinstance(op, _LOWER):
            lo = (_num(v, eng), isinstance(op, ast.GtE))
        elif isinstance(op, _UPPER):
            hi = (_num(v, eng), isinstance(op, ast.LtE))
        else:
            return Leaf(raw)
    else:
        return Leaf(raw)
    win = None
    if _call(q, "swing") and isinstance(q.args[1], ast.Constant):
        q, win = q.args[0], float(q.args[1].value)
        name = f"swing({ast.unparse(q)})"
    else:
        name = ast.unparse(q)
    one = lambda lo, hi, tag: Leaf(f"{raw}{tag}", name, lo, hi, scope=scope, hold=hold, window=win)
    if len(n.ops) == 2 and scope != "any":    # “介于”拆成上下限两条，便于和分开写的比较；任一炉膛的不能拆
        return ("and", [one(lo, (math.inf, True), " lo"), one((-math.inf, True), hi, " hi")])
    return one(lo, hi, "")


def _num(n: ast.AST, eng) -> float:
    try:
        return float(ast.literal_eval(n))
    except ValueError:
        if eng is None:
            raise
        return float(eng._val(eng.eval(ast.unparse(n))))      # 规程限值、联锁值 ± 数值
