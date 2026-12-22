"""FastAPI app. Step 3: read-only ontology browsing (开发说明 §6.8).

    uvicorn backend.api.main:app --reload        (from demo/)
"""
from __future__ import annotations

import mimetypes
from functools import lru_cache
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from ..ontology import versions as V
from ..ontology.model import Ontology
from ..store import db as store

app = FastAPI(title="裂解炉投料导航 Demo")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])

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


def brief(o: Ontology, oid: str) -> dict:
    x = o[oid]
    return {"id": oid, "name": x.name, "type": x.type, "category": o.category(oid), "status": x.status}


# --------------------------------------------------------------------- routes
@app.get("/api/ontology/versions")
def versions():
    c = con()
    try:
        return {"current": V.current_version(c), "versions": V.list_versions(c)}
    finally:
        c.close()


@app.get("/api/ontology/types")
def types(version: str | None = None):
    o = onto(version)
    counts: dict[str, int] = {}
    for x in o.objects.values():
        counts[x.type] = counts.get(x.type, 0) + 1
    return {"types": {k: {**v, "count": counts.get(k, 0)} for k, v in o.types["types"].items()},
            "relations": o.types["relations"]}


@app.get("/api/ontology/graph")
def graph(version: str | None = None, types: str | None = Query(None, description="逗号分隔的类型")):
    o = onto(version)
    keep = set(types.split(",")) if types else None
    nodes = [brief(o, oid) for oid in o.objects if keep is None or o[oid].type in keep]
    ids = {n["id"] for n in nodes}
    edges = [{"source": s, "target": d, "rel": r} for s, r, d in o.relations() if s in ids and d in ids]
    return {"version": o.version, "nodes": nodes, "edges": edges}


@app.get("/api/ontology/sfc")
def sfc(version: str | None = None):
    o = onto(version)
    return {"version": o.version, "sequence": [brief(o, s) | {"attrs": o[s].attrs} for s in o.sfc_sequence()]}


@app.get("/api/ontology/object/{oid:path}")
def obj(oid: str, version: str | None = None):
    o = onto(version)
    if oid not in o.objects:
        raise HTTPException(404, f"无对象 {oid}")
    x = o[oid]
    rl = o.types["relations"]

    def edges(direction):
        it = o.g.out_edges(oid, data=True) if direction == "out" else o.g.in_edges(oid, data=True)
        res = []
        for u, v, d in it:
            other = v if direction == "out" else u
            res.append({"rel": d["rel"], "rel_label": rl[d["rel"]]["label"], **brief(o, other)})
        return sorted(res, key=lambda e: (e["rel"], e["id"]))

    out = {"object": x.to_dict(), "category": o.category(oid),
           "type_label": o.types["types"][x.type]["label"], "version": o.version,
           "out": edges("out"), "in": edges("in")}
    if x.type in ("Step", "LoopBlock"):
        bound = o.inn(oid, "bound_to")
        rel = o.related(oid)
        out["sfc"] = {
            "criteria": [{"id": c, **o[c].attrs} for c in o.out(oid, "has_criterion")],
            "rules": [o[b].to_dict() for b in bound if o[b].type == "Rule"],
            "experiences": [o[b].to_dict() for b in bound if o[b].type == "Experience"],
            "risks": [o[b].to_dict() for b in bound if o[b].type == "RiskPattern"],
            "constraints": [o[b].to_dict() for b in bound if o[b].type == "Constraint"],
            "related_loops": [{"id": l, **o[l].attrs} for l in rel["loops"]],
            "related_signals": [{"id": s, **o[s].attrs} for s in rel["signals"]],
        }
    if x.type == "Signal":
        out["used_by"] = [brief(o, u) for u in o.used_by(oid)]
        out["loops"] = [brief(o, l) for l in o.inn(oid, "has_signal")]
    if x.type in ("Criterion", "Constraint", "Derived", "Rule"):
        out["signals"] = sorted(o.signals_closure([oid]))
    return out


@app.get("/api/ontology/diff")
def version_diff(a: str | None = None, b: str = Query(...)):
    c = con()
    try:
        return V.diff(c, a, b)
    finally:
        c.close()


from . import offline as _offline  # noqa: E402

_offline.ctx.update(con=lambda: con(), onto=lambda v: onto(v), db_path=lambda: DB_PATH)
app.include_router(_offline.router)


@app.get("/api/display/steps")
def display_steps():
    """步序显示名（config/ui.yaml）：规程编号 + 名称，页面用它代替内部 SFC 代码。"""
    from ..offline.data import ui_config
    ui = ui_config()
    return {"stages": ui["stages"], "codes": ui["codes"]}


from . import online as _online  # noqa: E402

_online.ctx.update(con=lambda: con(), db_path=lambda: DB_PATH)
app.include_router(_online.router)


# ------------------------------------------------------- built frontend (optional)
# Windows 注册表可能把 .js 映射成 text/plain，浏览器会拒绝执行模块脚本（页面空白）
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")

DIST = Path(__file__).resolve().parents[2] / "frontend" / "dist"
if DIST.exists():
    app.mount("/assets", StaticFiles(directory=DIST / "assets"), name="assets")

    @app.get("/{path:path}")
    def spa(path: str):
        return FileResponse(DIST / "index.html")
