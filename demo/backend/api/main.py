"""本体浏览接口（开发说明 §6.8），并汇总离线、在线接口。app 是开发命令用的免校验实例。

    uvicorn backend.api.main:app --reload        (from demo/)
"""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from fastapi import APIRouter, HTTPException, Query

from ..ontology import versions as V
from ..ontology.describe import EQUIPMENT, KNOWLEDGE, Describer
from ..ontology.model import Ontology
from ..store import db as store

router = APIRouter()

DB_PATH: Path | None = None        # tests may override


def con():
    return store.connect(DB_PATH)


@lru_cache(maxsize=8)
def _onto(version: str) -> Ontology:
    c = con()
    try:
        return V.load_version(c, version)
    finally:
        c.close()


def onto(version: str | None) -> Ontology:
    if not version:
        c = con()
        version = V.current_version(c)
        c.close()
        if not version:
            raise HTTPException(404, "本体尚未发布：运行 python -m backend.ontology publish")
    try:
        return _onto(version)
    except LookupError as e:
        raise HTTPException(404, str(e))


def brief(o: Ontology, oid: str, de: Describer | None = None) -> dict:
    x = o[oid]
    return {"id": oid, "name": x.name, "type": x.type, "category": o.category(oid), "status": x.status, **({"label": de.label(oid)} if de else {})}


# --------------------------------------------------------------------- routes
@router.get("/api/ontology/versions")
def versions():
    c = con()
    try:
        return {"current": V.current_version(c), "versions": V.list_versions(c)}
    finally:
        c.close()


@router.get("/api/ontology/types")
def types(version: str | None = None):
    o = onto(version)
    counts: dict[str, int] = {}
    for x in o.objects.values():
        counts[x.type] = counts.get(x.type, 0) + 1
    return {"types": {k: {**v, "count": counts.get(k, 0)} for k, v in o.types["types"].items()},
            "relations": o.types["relations"]}


@router.get("/api/ontology/graph")
def graph(version: str | None = None, types: str | None = Query(None, description="逗号分隔的类型")):
    o = onto(version)
    keep = set(types.split(",")) if types else None
    de = Describer(o)
    nodes = [brief(o, oid, de) for oid in o.objects if keep is None or o[oid].type in keep]
    ids = {n["id"] for n in nodes}
    edges = [{"source": s, "target": d, "rel": r} for s, r, d in o.relations() if s in ids and d in ids]
    return {"version": o.version, "nodes": nodes, "edges": edges}


@router.get("/api/ontology/topology")
def topology(version: str | None = None):
    """装置拓扑：公用系统 → 裂解炉 → 炉膛 → 炉管组 / 阀门 / 回路。"""
    o = onto(version)
    return {"version": o.version, **Describer(o).topology()}


@router.get("/api/ontology/sfc")
def sfc(version: str | None = None):
    o = onto(version)
    return {"version": o.version, "sequence": [brief(o, s) | {"attrs": o[s].attrs} for s in o.sfc_sequence()]}


@router.get("/api/ontology/object/{oid:path}")
def obj(oid: str, version: str | None = None):
    o = onto(version)
    if oid not in o.objects:
        raise HTTPException(404, f"无对象 {oid}")
    x = o[oid]
    rl = o.types["relations"]
    de = Describer(o)
    full = lambda b: o[b].to_dict() | {"view": de.view(b)}

    def edges(direction):
        it = o.g.out_edges(oid, data=True) if direction == "out" else o.g.in_edges(oid, data=True)
        res = []
        for u, v, d in it:
            other = v if direction == "out" else u
            res.append({"rel": d["rel"], "rel_label": rl[d["rel"]]["label"], "phrase": de.phrase(d["rel"], direction), **brief(o, other, de)})
        return sorted(res, key=lambda e: (e["rel"], e["id"]))

    out = {"object": x.to_dict(), "category": o.category(oid),
           "type_label": o.types["types"][x.type]["label"], "version": o.version,
           "out": edges("out"), "in": edges("in"), "view": de.view(oid)}
    if x.type in ("Step", "LoopBlock"):
        bound = o.inn(oid, "bound_to")
        rel = o.related(oid)
        out["sfc"] = {
            "criteria": [{"id": c, **o[c].attrs, "label": de.n["purposes"].get(o[c].attrs.get("purpose"), "判据"), "zh": de.criterion(o[c].attrs.get("expr"))} for c in o.out(oid, "has_criterion")],
            "rules": [full(b) for b in bound if o[b].type == "Rule"],
            "experiences": [full(b) for b in bound if o[b].type == "Experience"],
            "risks": [full(b) for b in bound if o[b].type == "RiskPattern"],
            "judgements": [full(b) for b in bound if o[b].type == "StateJudgement"],
            "ops": [full(b) for b in bound if o[b].type == "OpExperience"],
            "constraints": [o[b].to_dict() | {"row": de.constraint(b)} for b in bound if o[b].type == "Constraint"],
            "always": [de.constraint(c.id) for c in o.by_type("Constraint") if not o.out(c.id, "bound_to")],      # 没有限定步序的，全程监视
            "chain": de.chain(oid),
            "related_loops": [{"id": l, **o[l].attrs} for l in rel["loops"]],
            "related_signals": [{"id": s, **o[s].attrs} for s in rel["signals"]],
        }
    if x.type == "Signal":
        out["used_by"] = [brief(o, u, de) for u in o.used_by(oid)]
        out["loops"] = [brief(o, l, de) for l in o.inn(oid, "has_signal")]
    if x.type in EQUIPMENT or x.type == "Signal":
        out["constraints"] = de.constraints_of(oid)
    if x.type in ("SharedSystem", "ControlLoop", "Valve", "Coil"):
        out["used_by"] = [brief(o, u, de) for u in sorted({u for s in de.signals_of(oid) for u in o.used_by(s)})]
    if x.type in ("Criterion", "Constraint", "Derived", *KNOWLEDGE):
        out["signals"] = sorted(o.signals_closure([oid]))
    return out


@router.get("/api/ontology/diff")
def version_diff(a: str | None = None, b: str = Query(...)):
    c = con()
    try:
        return V.diff(c, a, b)
    finally:
        c.close()


from . import offline as _offline  # noqa: E402

_offline.ctx.update(con=lambda: con(), onto=lambda v: onto(v), db_path=lambda: DB_PATH)
router.include_router(_offline.router)


from . import mechanisms as _mechanisms  # noqa: E402

_mechanisms.ctx.update(onto=lambda v: onto(v))
router.include_router(_mechanisms.router)


@router.get("/api/display/steps")
def display_steps():
    """步序显示名（config/ui.yaml）：规程编号 + 名称，页面用它代替内部 SFC 代码。"""
    from ..offline.data import ui_config
    ui = ui_config()
    return {"stages": ui["stages"], "codes": ui["codes"]}


from . import online as _online  # noqa: E402

_online.ctx.update(con=lambda: con(), db_path=lambda: DB_PATH)
router.include_router(_online.router)


# 开发命令 / 测试用：不校验令牌、不加操作权。正式启动见 backend/run_server.py
from .app import create_app  # noqa: E402

app = create_app(open_access=True)
