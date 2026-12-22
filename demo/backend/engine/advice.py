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


@dataclass
class Choice:
    source: Obj                          # Rule 或 Experience
    kind: str                            # rule / experience
    params: dict[str, float]             # 建议幅度（经验取 median）
    ranges: dict[str, tuple[float, float]] = field(default_factory=dict)   # p25～p75
    skeleton: list[str] = field(default_factory=list)


def _cond(eng: Engine, expr: str | None, ctx: dict[str, Any]) -> bool:
    if not expr:
        return True
    try:
        return bool(eng._val(eng.eval(expr, extra=ctx)))
    except (ExprError, KeyError, TypeError):
        return False


def bound(onto: Ontology, code: str, type_: str, status: str | None = None) -> list[Obj]:
    sid = f"SFC:{code}"
    out = [onto[o] for o in onto.inn(sid, "bound_to") if onto[o].type == type_]
    return [o for o in out if status is None or o.status == status]


LEVEL_ORDER = ("推荐", "可选")


def match(e: Obj, ctx: dict[str, Any]) -> float | None:
    """适用条件的匹配程度：当前工况中，经验证据覆盖到的维度占比（无可比维度时为 None）。"""
    sc = e.attrs.get("scope") or {}
    keys = [k for k in sc if ctx.get(k) is not None]
    if not keys:
        return None
    return sum(str(ctx[k]) in sc[k] for k in keys) / len(keys)


def practice(e: Obj) -> str | None:
    """做法 = 骨架的第一个动作（先提量 / 先提燃料 / 提COT）。"""
    sk = e.attrs.get("skeleton") or []
    return sk[0] if sk else None


def rank_key(e: Obj, ctx: dict[str, Any], prefer: str | None = None):
    """候选排序（概要设计 v0.3 §3.3.4）：同一次投料保持同一做法 → 推荐级别 → 适用条件匹配程度 → 样本批次数；效果评价不参与。"""
    lv = e.attrs.get("level") or e.attrs.get("level_suggested")
    m = match(e, ctx)
    return (0 if prefer is None or practice(e) == prefer else 1,
            LEVEL_ORDER.index(lv) if lv in LEVEL_ORDER else len(LEVEL_ORDER), -(m if m is not None else 0),
            -e.attrs.get("effect", {}).get("batches", 0), e.id)


def candidates(onto: Ontology, code: str, ctx: dict[str, Any], eng: Engine | None = None,
               prefer: str | None = None) -> list[Obj]:
    eng = eng or Engine(onto)
    exps = [e for e in bound(onto, code, "Experience", "published") if _cond(eng, e.attrs.get("conditions"), ctx)]
    return sorted(exps, key=lambda o: rank_key(o, ctx, prefer))


def select(onto: Ontology, code: str, ctx: dict[str, Any], eng: Engine | None = None,
           prefer: str | None = None) -> Choice | None:
    """1 取已发布且条件成立的经验；2 多条时按 做法一致 → 推荐级别 → 匹配程度 → 样本批次数 排序；3 无则默认规则；4 幅度取 median。"""
    exps = candidates(onto, code, ctx, eng, prefer)
    if exps:
        e = exps[0]
        p = e.attrs.get("params", {})
        return Choice(e, "experience", {k: v["median"] for k, v in p.items() if v.get("median") is not None},
                      {k: (v.get("p25"), v.get("p75")) for k, v in p.items()}, list(e.attrs.get("skeleton", [])))
    rules = bound(onto, code, "Rule")
    if rules:
        r = rules[0]
        return Choice(r, "rule", dict(r.attrs.get("params", {})), {}, list(r.attrs.get("skeleton", [])))
    return None


def risk_hits(onto: Ontology, code: str, ctx: dict[str, Any], proposed: dict[str, float],
              eng: Engine | None = None) -> list[Obj]:
    """5 把 proposed.* 代入绑定的已发布风险经验 trigger，命中的返回。"""
    eng = eng or Engine(onto)
    c = dict(ctx, proposed=dict(proposed))
    return [r for r in bound(onto, code, "RiskPattern", "published") if _cond(eng, r.attrs.get("trigger"), c)]
