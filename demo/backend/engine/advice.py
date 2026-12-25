"""Rule / experience matching (开发说明 §7.5 “在线匹配”, §9.3).

Shared by offline replay validation (§8.6) and online navigation (§9).
Conditions and risk triggers are ontology expressions, evaluated by the same
Engine with the context values passed in as extra names.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from ..ontology.model import Obj, Ontology
from .expr import Engine, ExprError
from .specific import narrower


@dataclass
class Choice:
    source: Obj                          # Rule 或 Experience
    kind: str                            # rule / experience
    params: dict[str, float]             # 建议幅度（经验取 median）
    ranges: dict[str, tuple[float, float]] = field(default_factory=dict)   # p25～p75
    skeleton: list[str] = field(default_factory=list)


def _cond(eng: Engine, expr: str | None, ctx: dict[str, Any], strict: bool = False) -> bool:
    if not expr:
        return True
    if eng.bad and strict and eng._unusable(eng.expr_tags(expr, tuple(ctx))):
        return False                     # 条件要看的测点坏了：不能认定情况符合
    try:
        return bool(eng._val(eng.eval(expr, extra=ctx)))
    except (ExprError, KeyError, TypeError):
        return False


def bound(onto: Ontology, code: str, type_: str, status: str | None = None) -> list[Obj]:
    sid = f"SFC:{code}"
    out = [onto[o] for o in onto.inn(sid, "bound_to") if onto[o].type == type_]
    return [o for o in out if status is None or o.status == status]


LEVEL_ORDER = ("推荐", "可选")


def match(e: Obj, ctx: dict[str, Any], eng: Engine | None = None) -> float | None:
    """辅助条件的匹配程度：证据覆盖到的工况维度 + 专家补充的辅助条件，满足的占比（都没有时为 None）。只影响排序，不决定是否适用。"""
    sc = e.attrs.get("scope") or {}
    ok = [str(ctx[k]) in sc[k] for k in sc if ctx.get(k) is not None]
    if eng is not None:
        ok += [_cond(eng, x, ctx, True) for x in e.attrs.get("auxiliary") or []]
    return sum(ok) / len(ok) if ok else None


def practice(e: Obj) -> str | None:
    """做法 = 骨架的第一个动作（先提量 / 先提燃料 / 提COT）。"""
    sk = e.attrs.get("skeleton") or []
    return sk[0] if sk else None


def rank_key(e: Obj, ctx: dict[str, Any], prefer: str | None = None, eng: Engine | None = None):
    """逐项比较的依据（概要设计 v0.3 §3.3.4）；“适用条件更具体”是两两关系，在 ranked() 里处理，位于推荐级别之后。
    同一次投料保持同一做法 → 推荐级别 → 适用条件匹配程度 → 样本批次数；效果评价不参与。"""
    lv = e.attrs.get("level") or e.attrs.get("level_suggested")
    m = match(e, ctx, eng)
    return (0 if prefer is None or practice(e) == prefer else 1,
            LEVEL_ORDER.index(lv) if lv in LEVEL_ORDER else len(LEVEL_ORDER), -(m if m is not None else 0),
            -e.attrs.get("effect", {}).get("batches", 0), e.id)


RANK_BY = ("practice", "level", "match", "batches", "id")      # 与 rank_key 各项一一对应


def more_specific(b: Obj, a: Obj, eng: Engine | None = None) -> bool:
    """b 的必要条件比 a 更具体：b 成立时 a 必然成立，反过来不一定。"""
    return narrower(b.attrs.get("conditions"), a.attrs.get("conditions"), eng)


def ranked(exps: list[Obj], ctx: dict[str, Any], prefer: str | None = None, eng: Engine | None = None) -> list[Obj]:
    """做法一致 → 推荐级别 → 适用条件更具体 → 匹配程度 → 样本批次数。
    包含关系不是全序（多数经验互不包含），所以前两项相同的一组里逐个取：先排除“还有更具体的没取”的，再按其余各项取第一。"""
    key = {e.id: rank_key(e, ctx, prefer, eng) for e in exps}
    left, out = sorted(exps, key=lambda e: key[e.id]), []
    over = {e.id: {b.id for b in exps if b is not e and key[b.id][:2] == key[e.id][:2] and more_specific(b, e, eng)} for e in exps}
    while left:
        e = next(e for e in left if not over[e.id] & {x.id for x in left})
        out.append(e)
        left.remove(e)
    return out


def decided_by(first: Obj, second: Obj, ctx: dict[str, Any], prefer: str | None = None, eng: Engine | None = None) -> str:
    """第一名凭哪一项排在第二名前面：直接比较 rank_key，取第一个不同的项；级别相同而更具体的记为 specific。只用于说明，不参与排序。"""
    a, b = (rank_key(e, ctx, prefer, eng) for e in (first, second))
    if a[:2] == b[:2] and more_specific(first, second, eng):
        return "specific"
    return next((n for n, x, y in zip(RANK_BY, a, b) if x != y), "id")


def in_range(e: Obj, ctx: dict[str, Any]) -> bool:
    """经验的已确认范围（证据批次覆盖的数值范围，如热值）：当前值超出则该经验不覆盖当前状态。"""
    for k, (lo, hi) in (e.attrs.get("range") or {}).items():
        x = ctx.get(k)
        if x is not None and not lo <= float(x) <= hi:
            return False
    return True


def candidates(onto: Ontology, code: str, ctx: dict[str, Any], eng: Engine | None = None,
               prefer: str | None = None) -> list[Obj]:
    eng = eng or Engine(onto)
    exps = [e for e in bound(onto, code, "Experience", "published")
            if _cond(eng, e.attrs.get("conditions"), ctx, True) and in_range(e, ctx)]
    return ranked(exps, ctx, prefer, eng)


@dataclass
class Resolution:
    """候选选择的结果（概要设计 v0.3 §3.3.4、§3.3.5、表 3-6）。
    status: ok（有建议）/ uncovered（无规则或经验覆盖 → 只给参照案例）/ conflict（规则冲突 → 不给建议）。"""
    status: str
    choice: Choice | None = None
    rules: list[Obj] = field(default_factory=list)          # 冲突的规则，或超出范围的规则
    text: str = ""


def resolve(onto: Ontology, code: str, ctx: dict[str, Any], eng: Engine | None = None,
            prefer: str | None = None) -> Resolution:
    eng = eng or Engine(onto)
    exps = candidates(onto, code, ctx, eng, prefer)
    if exps:
        return Resolution("ok", _exp_choice(exps[0]))
    rules = bound(onto, code, "Rule")
    ok = [r for r in rules if _cond(eng, r.attrs.get("applies_when"), ctx)]
    if len(ok) > 1:
        sig = lambda r: (tuple(r.attrs.get("skeleton") or []), tuple(sorted((r.attrs.get("params") or {}).items())))
        if len({sig(r) for r in ok}) > 1:
            return Resolution("conflict", None, ok, "规则冲突：" + "、".join(r.id for r in ok) + " 同时适用但动作不同")
    if ok:
        r = ok[0]
        return Resolution("ok", Choice(r, "rule", dict(r.attrs.get("params", {})), {}, list(r.attrs.get("skeleton", []))))
    if rules:
        return Resolution("uncovered", None, rules, "当前状态超出规则与经验的已确认范围（" +
                          "；".join(f"{r.id}：{r.attrs.get('applies_text') or r.attrs.get('applies_when')}" for r in rules) + "）")
    return Resolution("uncovered", None, [], "本位置没有规则或经验")


def _exp_choice(e: Obj) -> Choice:
    p = e.attrs.get("params", {})
    return Choice(e, "experience", {k: v["median"] for k, v in p.items() if v.get("median") is not None},
                  {k: (v.get("p25"), v.get("p75")) for k, v in p.items()}, list(e.attrs.get("skeleton", [])))


def select(onto: Ontology, code: str, ctx: dict[str, Any], eng: Engine | None = None,
           prefer: str | None = None) -> Choice | None:
    """1 取已发布且条件成立的经验；2 多条时按 做法一致 → 推荐级别 → 适用条件更具体 → 匹配程度 → 样本批次数 排序；3 无则默认规则；4 幅度取 median。"""
    r = resolve(onto, code, ctx, eng, prefer)
    return r.choice


def risk_hits(onto: Ontology, code: str, ctx: dict[str, Any], proposed: dict[str, float],
              eng: Engine | None = None) -> list[Obj]:
    """5 把 proposed.* 代入绑定的已发布风险经验 trigger，命中的返回。"""
    eng = eng or Engine(onto)
    c = dict(ctx, proposed=dict(proposed))
    return [r for r in bound(onto, code, "RiskPattern", "published") if _cond(eng, r.attrs.get("trigger"), c)]
