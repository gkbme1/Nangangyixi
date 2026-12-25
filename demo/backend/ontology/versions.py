"""Ontology versions in SQLite (开发说明 §6.1, §6.7).

A version is a full snapshot of objects + relations (a few hundred rows).
Experiences / risk patterns produced offline live in onto_object with
version='working' until they are published together with a new version.
"""
from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime

from .loader import load_definitions
from .model import Obj, Ontology

WORKING = "working"


def _obj_json(o: Obj) -> str:
    return json.dumps(o.to_dict(), ensure_ascii=False, sort_keys=True, default=str)


def fingerprint(onto: Ontology) -> str:
    h = hashlib.sha256()
    for oid in sorted(onto.objects):
        h.update(_obj_json(onto.objects[oid]).encode())
    for r in onto.relations():
        h.update("|".join(r).encode())
    return h.hexdigest()[:16]


def list_versions(con: sqlite3.Connection) -> list[dict]:
    rows = con.execute("SELECT * FROM onto_version ORDER BY created_ts, version").fetchall()
    return [{**dict(r), "diff": json.loads(r["diff_json"] or "{}")} for r in rows]


def current_version(con: sqlite3.Connection) -> str | None:
    r = con.execute("SELECT version FROM onto_version WHERE status='published' "
                    "ORDER BY created_ts DESC, rowid DESC LIMIT 1").fetchone()
    return r["version"] if r else None


def load_version(con: sqlite3.Connection, version: str | None = None) -> Ontology:
    version = version or current_version(con)
    if version is None:
        raise LookupError("本体还没有发布版本")
    types = load_definitions().types
    onto = Ontology(types, version)
    for r in con.execute("SELECT data_json, status FROM onto_object WHERE version=? AND id != '__meta__'", (version,)):
        d = json.loads(r["data_json"])
        onto.add(Obj(d["id"], d["type"], d.get("name", ""), d.get("attrs", {}), d.get("status")))
    for r in con.execute("SELECT src, rel, dst FROM onto_relation WHERE version=?", (version,)):
        onto.rel(r["src"], r["rel"], r["dst"])
    meta_row = con.execute("SELECT data_json FROM onto_object WHERE version=? AND id='__meta__'", (version,)).fetchone()
    onto.meta = json.loads(meta_row["data_json"]) if meta_row else {}
    return onto


def _snapshot_objects(con, version) -> dict[str, str]:
    return {r["id"]: r["data_json"] for r in
            con.execute("SELECT id, data_json FROM onto_object WHERE version=? AND id != '__meta__'", (version,))}


def _snapshot_relations(con, version) -> set[tuple]:
    return {tuple(r) for r in con.execute("SELECT src, rel, dst FROM onto_relation WHERE version=?", (version,))}


def diff(con: sqlite3.Connection, a: str | None, b: str) -> dict:
    oa = _snapshot_objects(con, a) if a else {}
    ob = _snapshot_objects(con, b)
    ra = _snapshot_relations(con, a) if a else set()
    rb = _snapshot_relations(con, b)
    return {
        "added": sorted(set(ob) - set(oa)),
        "removed": sorted(set(oa) - set(ob)),
        "modified": sorted(k for k in set(oa) & set(ob) if oa[k] != ob[k]),
        "relations_added": len(rb - ra),
        "relations_removed": len(ra - rb),
    }


def working_items(con: sqlite3.Connection) -> list[Obj]:
    """离线产生、尚未发布的经验 / 风险经验（status=confirmed 的随下一版本发布）。"""
    out = []
    for r in con.execute("SELECT data_json, status FROM onto_object WHERE version=?", (WORKING,)):
        d = json.loads(r["data_json"])
        out.append(Obj(d["id"], d["type"], d.get("name", ""), d.get("attrs", {}), r["status"]))
    return out


def build_candidate(con: sqlite3.Connection, onto: Ontology | None = None) -> Ontology:
    """待发布版本 = 当前定义文件 + 上一版本已发布的经验 + 已确认的经验（§6.7）。"""
    onto = onto or load_definitions()
    prev = current_version(con)
    if prev:
        # 沿用上一版本中已发布的经验（被驳回的除外）
        rejected = {w.id for w in working_items(con) if w.status == "rejected"}
        for r in con.execute("SELECT data_json, status FROM onto_object WHERE version=? AND status='published'", (prev,)):
            d = json.loads(r["data_json"])
            if d["id"] not in onto.objects and d["id"] not in rejected:
                _add_experience(onto, d, "published")
    for w in working_items(con):
        if w.status == "confirmed":
            d = w.to_dict()
            onto.objects.pop(w.id, None)
            if w.id in onto.g:
                onto.g.remove_node(w.id)
            _add_experience(onto, d, "published")
    return onto


def publish(con: sqlite3.Connection, onto: Ontology | None = None, note: str = "",
            include_working: bool = True) -> tuple[str, bool]:
    """Publish definitions (+ confirmed experiences) as a new version if anything changed.
    Returns (version, created)."""
    onto = build_candidate(con, onto) if include_working else (onto or load_definitions())
    prev = current_version(con)
    fp = fingerprint(onto)
    if prev:
        prev_fp = con.execute("SELECT data_json FROM onto_object WHERE version=? AND id='__meta__'", (prev,)).fetchone()
        if prev_fp and json.loads(prev_fp["data_json"]).get("fingerprint") == fp:
            return prev, False
    n = con.execute("SELECT COUNT(*) FROM onto_version WHERE version != ?", (WORKING,)).fetchone()[0]
    ver = f"v{n + 1}"
    con.executemany("INSERT INTO onto_object (id, version, type, data_json, status) VALUES (?,?,?,?,?)",
                    [(o.id, ver, o.type, _obj_json(o), o.status) for o in onto.objects.values()])
    meta = dict(getattr(onto, "meta", {}), fingerprint=fp)
    con.execute("INSERT INTO onto_object (id, version, type, data_json, status) VALUES ('__meta__',?,?,?,NULL)",
                (ver, "Meta", json.dumps(meta, ensure_ascii=False)))
    con.executemany("INSERT INTO onto_relation (src, rel, dst, version) VALUES (?,?,?,?)",
                    [(s, r, d, ver) for s, r, d in onto.relations()])
    d = diff(con, prev, ver)
    con.execute("INSERT INTO onto_version (version, created_ts, status, note, diff_json) VALUES (?,?,?,?,?)",
                (ver, datetime.now().isoformat(timespec="seconds"), "published", note, json.dumps(d, ensure_ascii=False)))
    if include_working:
        con.execute("UPDATE onto_object SET status='published' WHERE version=? AND status='confirmed'", (WORKING,))
    con.commit()
    return ver, True


def _add_experience(onto: Ontology, d: dict, status: str) -> None:
    """经验 / 风险经验加入对象图：bound_to 步，acts_on 回路，derived_from 证据来源。"""
    a = d.get("attrs", {})
    onto.add(Obj(d["id"], d["type"], d.get("name", d["id"]), a, status))
    bind = a.get("bind_to")
    for b in a.get("stages") or [bind]:              # 事件级操作可以属于几个阶段
        if b and f"SFC:{b}" in onto.objects:
            onto.rel(d["id"], "bound_to", f"SFC:{b}")
    fid = getattr(onto, "meta", {}).get("main_furnace", "F-001")
    for kind in a.get("acts_on", []):
        for lp in onto.loops_of_kind(fid, kind):
            onto.rel(d["id"], "acts_on", lp)
    for src in a.get("sources", []):
        if src in onto.objects:
            onto.rel(d["id"], "derived_from", src)
