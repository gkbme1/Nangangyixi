"""Offline API (开发说明 §8.2–8.4): batch overview, detail (trend, log window,
annotations, boundary edits) and cross-batch comparison."""
from __future__ import annotations

import json
import time
from datetime import datetime

import numpy as np
import pandas as pd
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field

from ..engine import advice
from ..engine.expr import Engine
from ..offline import data as D
from ..offline import review as RV
from ..offline import situation as SI
from ..online import suggest as SG
from ..ontology.model import Obj
from ..store.timeseries import read_wide
from .access import actor

router = APIRouter(prefix="/api")

# main.py 注入：con() 打开数据库，onto(None) 取当前发布版本
ctx: dict = {}


def _con():
    return ctx["con"]()


def _onto():
    return ctx["onto"](None)


def _rel(ts, t0) -> float:
    return (pd.Timestamp(ts) - t0).total_seconds()


def _clean(v):
    if isinstance(v, float) and (np.isnan(v) or np.isinf(v)):
        return None
    return v


def _arr(s: pd.Series, step: int) -> list:
    x = s.iloc[::step].to_numpy(dtype=float)
    return [None if np.isnan(v) else round(float(v), 4) for v in x]


# ------------------------------------------------------------------ overview
def _strategies(onto, segs: list[dict], ops: list[dict]) -> list[dict]:
    """各循环块识别出的做法：每轮第一个主导动作（本体 leading）是什么，各有几轮。"""
    out = []
    for blk in (s for s in segs if s["kind"] == "loop" and s["instance_of"] in onto.objects):
        leading = set(onto[blk["instance_of"]].attrs.get("leading", []))
        n: dict[str, int] = {}
        for r in (s for s in segs if s["kind"] == "round" and s["parent"] == blk["code"]):
            first = next((o["symbol"] for o in ops if r["start_ts"] <= o["ts"] <= r["end_ts"] and o["symbol"] in leading), None)
            if first:
                n[first] = n.get(first, 0) + 1
        out.append({"code": blk["code"], "firsts": n})
    return out


@router.get("/display/overview-links")
def overview_links():
    """总览页各列链接到的本体对象，全部由当前本体查出。"""
    onto = _onto()
    cfg = D.ui_config()["overview_links"]
    steps = {o.attrs["code"]: o.id for o in onto.by_type("Step", "LoopBlock")}
    refs = {code: [{"id": k, "type": onto[k].type, "name": onto[k].name, "skeleton": onto[k].attrs.get("skeleton") or []}
                   for k in onto.inn(oid, "bound_to") if onto[k].type in ("Rule", "Experience")]
            for code, oid in steps.items()}
    return {"steps": steps, "refs": refs, "interlocks": {o.name.removesuffix("联锁"): o.id for o in onto.by_type("Interlock")},
            "hv_level": cfg["hv_level"] if cfg["hv_level"] in onto.objects else None, "minimum": cfg["minimum"]}


@router.get("/batches")
def batches():
    con = _con()
    try:
        out = []
        n_logs = dict(con.execute("SELECT batch_id, COUNT(*) FROM op_log WHERE symbol IS NOT NULL GROUP BY batch_id").fetchall())
        n_ann = dict(con.execute(
            "SELECT o.batch_id, COUNT(DISTINCT a.op_log_id) FROM annotation a JOIN op_log o ON o.id=a.op_log_id "
            "GROUP BY o.batch_id").fetchall())
        pre = RV.prescreen_all(con)
        rvs = RV.reviews(con)
        onto = _onto()
        ops: dict[str, list] = {}
        for o in con.execute("SELECT batch_id, ts, symbol FROM op_log WHERE symbol IS NOT NULL ORDER BY ts, id"):
            ops.setdefault(o["batch_id"], []).append(o)
        for b in con.execute("SELECT * FROM batch ORDER BY start_ts"):
            b = dict(b)
            st = json.loads(b["stats_json"] or "{}")
            rec = st.get("recognized", {})
            t0 = pd.Timestamp(b["start_ts"])
            segs = [s for s in D.segments(con, b["id"]) if s["end_ts"]]
            out.append({
                "id": b["id"], "furnace": b["furnace"], "start_ts": b["start_ts"], "result": b["result"],
                "trip_cause": b["trip_cause"], "hv": b["hv"], "hv_level": b["hv_level"],
                "strategy": b["strategy_label"], "strategies": _strategies(onto, segs, ops.get(b["id"], [])), "total_min": rec.get("total_min", st.get("total_min")),
                "rounds": sum(rec.get("rounds", {}).values()) if rec else None,
                "cot_min": st.get("cot_min"), "feed_p_margin_min": st.get("feed_p_margin_min"),
                "annotated": n_ann.get(b["id"], 0), "annotatable": n_logs.get(b["id"], 0),
                "conditions": RV.conditions(b), "prescreen": pre.get(b["id"]),
                "review": {k: v for k, v in rvs[b["id"]].items() if k != "prescreen_json"} if b["id"] in rvs else None,
                "segments": [{"kind": s["kind"], "code": s["code"], "s": _rel(s["start_ts"], t0) / 60,
                              "e": _rel(s["end_ts"], t0) / 60} for s in segs if s["code"] != "PREP"],
            })
        return out
    finally:
        con.close()


class ReviewIn(BaseModel):
    usage: str
    reason: str = ""
    reviewer: str | None = None


@router.post("/batches/{bid}/review")
def review_batch(bid: str, r: ReviewIn):
    """专家确定批次用途（参考 / 异常 / 排除 / 待确定），记录确定人、时间、理由和当时的初筛意见。"""
    con = _con()
    try:
        return RV.set_review(con, bid, r.usage, r.reason, actor(r.reviewer))
    except KeyError:
        raise HTTPException(404, f"无批次 {bid}")
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@router.post("/batches/review/accept-prescreen")
def accept_prescreen():
    """按初筛意见批量确定尚未确定的批次（参考 / 异常）；初筛为“待确定”的仍需逐个判断。"""
    con = _con()
    try:
        return RV.accept_prescreen(con, actor())
    finally:
        con.close()


# -------------------------------------------------------------------- detail
@router.get("/batches/{bid}")
def batch(bid: str):
    con = _con()
    try:
        r = con.execute("SELECT * FROM batch WHERE id=?", (bid,)).fetchone()
        if not r:
            raise HTTPException(404, f"无批次 {bid}")
        b = dict(r)
        b["stats"] = json.loads(b.pop("stats_json") or "{}")
        b["style"] = json.loads(b.pop("style_json") or "{}")
        b["conditions"] = RV.conditions({**b, "cond_json": b.pop("cond_json", None)})
        b["prescreen"] = RV.prescreen_all(con).get(bid)
        rv = RV.reviews(con).get(bid)
        b["review"] = {k: v for k, v in rv.items() if k != "prescreen_json"} if rv else None
        b["usage_text"] = RV.cfg()["usage"]
        segs = D.segments(con, bid)
        onto = _onto()
        names = {o.attrs["code"]: o.attrs["name"] for o in onto.by_type("Step", "LoopBlock")}
        for s in segs:
            s["name"] = names.get(s["code"].split("#")[0], "")
        return {"batch": b, "segments": segs, "log_window": D.ui_config()["log_window"]}
    finally:
        con.close()


@router.get("/batches/{bid}/trend")
def trend(bid: str, step: int | None = None):
    onto = _onto()
    cfg = D.ui_config()
    step = step or cfg["trend_step_s"]
    res = D.Resolver(onto)
    tags = set()
    for g in cfg["trend_groups"]:
        for s in g.get("series", []):
            for ks in res.per_hearth(s["expr"]).values():
                tags |= set(ks)
        for cid in g.get("constraints", []):
            if cid in onto.objects:
                tags |= set(onto.out(cid, "input"))
    wide = read_wide(bid, sorted(tags))
    t0 = wide.index[0]
    groups = []
    for g in cfg["trend_groups"]:
        series = []
        for s in g.get("series", []):
            for h, ser in D.series_for(res, wide, s["expr"], s.get("agg", "mean")).items():
                series.append({"name": f"{s['label']} {h}".strip(), "hearth": h, "dashed": s.get("dashed", False),
                               "data": _arr(ser, step)})
        for m in D.constraint_margins(onto, res, wide, g.get("constraints", [])):
            series.append({"name": f"{m['name']} {m['group']}", "hearth": m["group"], "constraint": m["id"],
                           "data": _arr(m["series"], step)})
        groups.append({"name": g["name"], "unit": g["unit"], "bands": g.get("bands"), "series": series})
    return {"t0": str(t0), "step_s": step, "n": len(wide.iloc[::step]), "groups": groups}


@router.get("/batches/{bid}/logs")
def logs(bid: str, start: str | None = None, end: str | None = None, pre_min: float = 10, post_min: float = 10,
         segment_id: int | None = None):
    """时间窗内的日志与报警；与当前段对应步 / 循环块相关的回路和信号（由本体关系推出）置顶。"""
    con = _con()
    onto = _onto()
    try:
        seg = None
        if segment_id is not None:
            seg = con.execute("SELECT * FROM segment WHERE id=?", (segment_id,)).fetchone()
            if seg:
                start, end = seg["start_ts"], seg["end_ts"]
        ops = D.load_ops(con, bid)
        if start and end:
            lo = pd.Timestamp(start) - pd.Timedelta(minutes=pre_min)
            hi = pd.Timestamp(end) + pd.Timedelta(minutes=post_min)
            ops = ops[(ops["ts"] >= lo) & (ops["ts"] <= hi)]
        else:
            lo = hi = None
        related = {"loops": [], "signals": []}
        if seg and seg["instance_of"] in onto.objects:
            related = onto.related(seg["instance_of"], onto.meta.get("main_furnace"))   # 历史批次来自主炉
        rl, rs = set(related["loops"]), set(related["signals"])
        anns = {}
        for a in con.execute("SELECT * FROM annotation WHERE op_log_id IS NOT NULL ORDER BY id"):
            anns[a["op_log_id"]] = {"label": a["label"], "note": a["note"]}
        rows = []
        leading = _leading(onto)
        for o in ops.astype(object).where(ops.notna(), None).itertuples():
            relevant = bool(seg) and ((o.loop_ref in rl) or (o.tag in rs))
            rows.append({"id": o.id, "ts": str(o.ts), "tag": o.tag, "action": o.action,
                         "old": _clean(o.old_value), "new": _clean(o.new_value), "actor": o.actor, "source": o.source,
                         "note": o.note, "symbol": o.symbol, "loop": o.loop_ref, "relevant": relevant,
                         "label": anns.get(o.id, {}).get("label"),
                         "suggest": suggest_label(leading, o.symbol, o.loop_ref, o.action)})
        rows = [{k: _clean(v) for k, v in r.items()} for r in rows]
        rows.sort(key=lambda r: (not r["relevant"], r["ts"]))
        al = [dict(a) for a in con.execute("SELECT * FROM alarm WHERE batch_id=? ORDER BY ts_on", (bid,))]
        if lo is not None:
            al = [a for a in al if pd.Timestamp(a["ts_on"]) <= hi and (a["ts_off"] is None or pd.Timestamp(a["ts_off"]) >= lo)]
        return {"window": [str(lo) if lo is not None else None, str(hi) if hi is not None else None],
                "related": related, "logs": rows, "alarms": al}
    finally:
        con.close()


# --------------------------------------------------------------- annotations
class Ann(BaseModel):
    op_log_id: int | None = None
    segment_id: int | None = None
    label: str | None             # None = 清除
    note: str = ""


def _leading(onto) -> set[str]:
    return {s for o in onto.by_type("LoopBlock") for s in o.attrs.get("leading", [])}


def suggest_label(leading: set[str], symbol, loop, action) -> str | None:
    """系统建议的日志标签：按动作符号与本体关系（主导动作 / 回路归属）推出，只作提示，不入库。"""
    if symbol:
        return "direct" if symbol in leading else "response"
    if action == "ACK" or (loop is None and action in ("SP", "OP")):     # 报警确认；不属于本炉任何回路（其他单元操作）
        return "irrelevant"
    return None


LOG_LABELS = {"direct", "response", "irrelevant", "unsure"}
SEG_LABELS = {"normal", "over", "under"}


@router.post("/annotations")
def annotate(a: Ann):
    if (a.op_log_id is None) == (a.segment_id is None):
        raise HTTPException(400, "op_log_id 与 segment_id 二选一")
    allowed = LOG_LABELS if a.op_log_id is not None else SEG_LABELS
    if a.label is not None and a.label not in allowed:
        raise HTTPException(400, f"标签只能是 {sorted(allowed)}")
    con = _con()
    try:
        col, val = ("op_log_id", a.op_log_id) if a.op_log_id is not None else ("segment_id", a.segment_id)
        con.execute(f"DELETE FROM annotation WHERE {col}=?", (val,))
        if a.label:
            con.execute(f"INSERT INTO annotation ({col}, label, note, user, ts) VALUES (?,?,?,?,?)",
                        (val, a.label, a.note, actor("demo"), datetime.now().isoformat(timespec="seconds")))
        con.commit()
        return {"ok": True}
    finally:
        con.close()


@router.post("/batches/{bid}/annotations/preset")
def preset(bid: str):
    """一键采纳系统建议：只写还没有人工标注的日志和轮，不覆盖人工标注。"""
    con = _con()
    onto = _onto()
    try:
        segs = D.segments(con, bid)
        leading = _leading(onto)
        manual = {c: {r[c] for r in con.execute(f"SELECT {c} FROM annotation WHERE {c} IS NOT NULL AND user != 'preset'")}
                  for c in ("op_log_id", "segment_id")}
        ops = D.load_ops(con, bid)
        n = 0
        ops = ops.astype(object).where(ops.notna(), None)
        for o in ops.itertuples():
            lab = suggest_label(leading, o.symbol, o.loop_ref, o.action)
            if lab is None or o.id in manual["op_log_id"]:
                continue
            con.execute("DELETE FROM annotation WHERE op_log_id=?", (o.id,))
            con.execute("INSERT INTO annotation (op_log_id, label, note, user, ts) VALUES (?,?,?,?,?)",
                        (o.id, lab, "预置", "preset", datetime.now().isoformat(timespec="seconds")))
            n += 1
        # 剧本中标记“调过头”的轮 → 过量
        truth_over = {r["code"] for r in con.execute(
            "SELECT code FROM truth_segment WHERE batch_id=? AND note LIKE '调过头%'", (bid,))}
        for s in segs:
            if s["kind"] == "round" and s["code"] in truth_over and s["id"] not in manual["segment_id"]:
                con.execute("DELETE FROM annotation WHERE segment_id=?", (s["id"],))
                con.execute("INSERT INTO annotation (segment_id, label, note, user, ts) VALUES (?,?,?,?,?)",
                            (s["id"], "over", "预置", "preset", datetime.now().isoformat(timespec="seconds")))
        con.commit()
        return {"labeled": n}
    finally:
        con.close()


class SegEdit(BaseModel):
    start_ts: str
    end_ts: str


@router.put("/segments/{sid}")
def edit_segment(sid: int, e: SegEdit):
    """人工调整边界：另存一条 manual 记录（自动结果保留，重新识别不会覆盖人工修正）。"""
    con = _con()
    try:
        s = con.execute("SELECT * FROM segment WHERE id=?", (sid,)).fetchone()
        if not s:
            raise HTTPException(404, "无此段")
        if pd.Timestamp(e.end_ts) <= pd.Timestamp(e.start_ts):
            raise HTTPException(400, "终点须晚于起点")
        st, en = str(pd.Timestamp(e.start_ts).floor("s")), str(pd.Timestamp(e.end_ts).floor("s"))
        if s["auto_or_manual"] == "manual":
            con.execute("UPDATE segment SET start_ts=?, end_ts=? WHERE id=?", (st, en, sid))
            new_id = sid
        else:
            con.execute("DELETE FROM segment WHERE batch_id=? AND kind=? AND code=? AND auto_or_manual='manual'",
                        (s["batch_id"], s["kind"], s["code"]))
            cur = con.execute(
                "INSERT INTO segment (batch_id, kind, code, parent, start_ts, end_ts, auto_or_manual, instance_of, onto_version)"
                " VALUES (?,?,?,?,?,?,'manual',?,?)",
                (s["batch_id"], s["kind"], s["code"], s["parent"], st, en, s["instance_of"], s["onto_version"]))
            new_id = cur.lastrowid
        con.commit()
        return {"id": new_id}
    finally:
        con.close()


@router.delete("/segments/{sid}/manual")
def revert_segment(sid: int):
    con = _con()
    try:
        s = con.execute("SELECT * FROM segment WHERE id=?", (sid,)).fetchone()
        if s:
            con.execute("DELETE FROM segment WHERE batch_id=? AND kind=? AND code=? AND auto_or_manual='manual'",
                        (s["batch_id"], s["kind"], s["code"]))
            con.commit()
        return {"ok": True}
    finally:
        con.close()


# ------------------------------------------------------------------- compare
@router.get("/compare")
def compare(block: str, batches: str):
    """同一循环块在多个批次中按轮次对齐（每轮起点 = 0）叠加，并列出每轮动作序列与参数。"""
    onto = _onto()
    cfg = D.ui_config()["compare"]
    res = D.Resolver(onto)
    ids = [b for b in batches.split(",") if b]
    con = _con()
    try:
        out_series = {s["key"]: [] for s in cfg["series"]}
        table = []
        for bid in ids:
            tags = sorted({k for s in cfg["series"] for e in [s["expr"]]
                           for ks in (res.per_hearth(e if e.split(".")[-1] not in res.eng.derived else "h.fg_p").values())
                           for k in ks})
            wide = read_wide(bid, tags)
            feats = [f for f in D.round_features(con, bid, onto, wide=wide) if f["block"] == block]
            table.extend(feats)
            ser = {s["key"]: pd.concat(D.series_for(res, wide, s["expr"]).values(), axis=1).mean(axis=1)
                   for s in cfg["series"]}
            for f in feats:
                st = pd.Timestamp(f["start_ts"])
                for s in cfg["series"]:
                    x = ser[s["key"]].loc[st - pd.Timedelta(seconds=cfg["pre_s"]): st + pd.Timedelta(seconds=cfg["post_s"])]
                    rel = [(t - st).total_seconds() for t in x.index]
                    base = float(ser[s["key"]].loc[:st].iloc[-1]) if s.get("relative") else 0.0
                    vals = (x.to_numpy(dtype=float) - base)
                    out_series[s["key"]].append({"batch": bid, "round": f["round"],
                                                 "points": [[r, round(float(v), 3)] for r, v in
                                                            list(zip(rel, vals))[::5] if not np.isnan(v)]})
        skel: dict[str, list] = {}
        for f in table:
            skel.setdefault(f["skeleton_text"], []).append(f"{f['batch']} {f['round']}")
        return D.jsonable({"block": block, "series_meta": cfg["series"], "series": out_series, "rounds": table,
                           "skeletons": [{"skeleton": k, "count": len(v), "rounds": v} for k, v in
                                         sorted(skel.items(), key=lambda kv: -len(kv[1]))]})
    finally:
        con.close()


# --------------------------------------------------------------- experiences
from ..offline import experience as X          # noqa: E402
from ..offline import validate as VAL          # noqa: E402
from ..offline import cases as CA              # noqa: E402
from ..offline import differ as DF             # noqa: E402
from ..offline import evidence as EV           # noqa: E402
from ..offline import effect as EF            # noqa: E402
from ..offline import stage as ST             # noqa: E402
from ..offline import scenes as SC             # noqa: E402
from ..offline import ops as OP                # noqa: E402
from ..offline import scope as OS              # noqa: E402
from ..offline import setup as SU              # noqa: E402
from ..ontology import versions as _V          # noqa: E402

_last_report: dict = {}


def _related(a: Obj, b: Obj, eng: Engine) -> dict | None:
    """a 与 b 的适用条件谁更具体；互不包含时返回 None。"""
    up = advice.more_specific(a, b, eng)
    if not up and not advice.more_specific(b, a, eng):
        return None
    return {"id": b.id, "narrower": up, "level": b.attrs.get("level") or b.attrs.get("level_suggested"), "batches": b.attrs.get("effect", {}).get("batches", 0),
            "same_practice": advice.practice(a) == advice.practice(b), "extra": SG.extra_text(a, b, eng) if up else SG.extra_text(b, a, eng)}


@router.get("/experiences")
def experiences():
    con = _con()
    try:
        n_ref = sum(1 for u in RV.usage_of(con).values() if u == "reference")
        CA.migrate(con)
        items = X.list_items(con)
        for i in items:                             # 条件组由表达式还原；还原不了的（手写）为 null，页面按原文显示
            e = i["attrs"].get("conditions") or i["attrs"].get("trigger")
            i["situation"] = SI.tree(e)
            i["situation_text"] = i["name"].split("：")[-1] if i["type"] == "StateJudgement" else SI.text(i["situation"]) if i["situation"] or not e else e
            if i["type"] == OP.TYPE:
                i["situation_text"] = OP.trigger_text(i["attrs"]) or ("进入本步后" if i["attrs"]["op_scope"] == OS.STAGE else "待分析")
            i["op_scope"] = i["attrs"].get("op_scope", OS.ROUND)
            i["auxiliary"] = SI.tree(" and ".join(f"({x})" for x in i["attrs"].get("auxiliary") or []))
        eng = Engine(_onto())
        live = [i for i in items if i["type"] == "Experience" and i["status"] in ("confirmed", "published")]
        obj = lambda i: Obj(i["id"], "Experience", i["name"], i["attrs"], i["status"])
        for i in items:                             # 与已确认 / 已发布经验的包含关系：确认时提醒在线会先用哪条
            if i["type"] == "Experience" and i["status"] != "rejected":
                i["related"] = [r for x in live if x["id"] != i["id"] and x["attrs"]["bind_to"] == i["attrs"]["bind_to"]
                                and (r := _related(obj(i), obj(x), eng))]
        return {"items": items, "current_version": _V.current_version(con), "n_reference": n_ref,
                "levels": list(D.offline_config()["extract"]["levels"]),
                "last_report": _last_report.get("report"), "ai": LLM.public()}
    finally:
        con.close()


@router.post("/experiences/extract")
@SU.steady
def extract_experiences():
    con = _con()
    try:
        return X.extract(con, _onto())
    finally:
        con.close()


@router.put("/experiences/{oid}")
def edit_experience(oid: str, changes: dict):
    con = _con()
    try:
        for k in ("conditions", "trigger"):
            if changes.get(k):
                SI.check_expr(_onto(), str(changes[k]))
        return X.update(con, oid, changes, actor("工艺工程师"))
    except KeyError:
        raise HTTPException(404, f"无此经验 {oid}")
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@SU.steady
def _rated(fn):
    con = _con()
    try:
        onto = _onto()
        CA.migrate(con)
        return D.jsonable(fn(con, onto, DI.rounds(con, onto), X.list_items(con)))
    except KeyError as e:
        raise HTTPException(404, f"无此条目 {e}")
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


def _case(items: list[dict], oid: str) -> dict:
    i = next((i for i in items if i["id"] == oid and i["type"] == "Case"), None)
    if i is None:
        raise KeyError(oid)
    return i


@router.get("/experiences/assess")
def assess_experiences():
    """每条经验的可信程度、条件分类、动态响应、冲突与待确认问题，由证据轮实时统计。"""
    return _rated(_assess)


def _assess(con, onto, rs, items) -> dict:
    key = DI._cache["key"]
    ops = OS.analyse(con, onto, rs, key)
    out = {i["id"]: EV.assess(onto, i, rs, items, key, ops) for i in items if i["type"] != "Case"}
    by = {i["id"]: i for i in items}
    for k, a in out.items():
        a["moved_out"] = OP.moved_out(by[k], ops)
        a["card"] = OP.card(by[k], a)
    return out


@router.get("/experiences/ops")
def op_scopes():
    """每种操作的作用范围（阶段级 / 单轮级 / 事件级）与变量清单。"""
    def run(con, onto, rs, items):
        gs = [{**g, "variables": [{"id": k, "label": v.get("label", k), "unit": v.get("unit")} for k, v in OS.variables().items() if v["group"] == g["id"] and not v.get("off")]} for g in OS.cfg()["groups"]]
        return {"rows": OP.table(OS.analyse(con, onto, rs, DI._cache["key"])), "scopes": list(OS.SCOPES), "groups": gs, "unrecorded": OS.cfg().get("unrecorded", [])}
    return _rated(run)


class SetupIn(BaseModel):
    layer: list[str]
    differ: list[str]
    event: list[str]
    ops_off: list[str] = []
    swing_s: float


def _setup(fn=None) -> dict:
    con = _con()
    try:
        if fn:
            fn()
        return SU.view(con, _onto())
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"设置没有保存：{e.strerror}")
    finally:
        con.close()


@router.get("/extract-setup")
def extract_setup():
    """提炼设置：看哪些变量、看什么变化、统计哪些操作。"""
    return _setup()


@router.put("/extract-setup")
def save_extract_setup(d: SetupIn):
    """只影响下一次提取，已确认、已发布的经验不变。"""
    return _setup(lambda: SU.save(d.model_dump(), _onto(), actor("工艺工程师")))


@router.delete("/extract-setup")
def reset_extract_setup():
    return _setup(SU.reset)


class ScopeIn(BaseModel):
    scope: str | None = None            # None：恢复系统初判


@router.put("/experiences/ops/{key}")
def set_op_scope(key: str, s: ScopeIn):
    """专家改作用范围。只记下来，点“一键提取”后按新的范围重新生成。"""
    def run(con, onto, rs, items):
        if key not in {r["key"] for r in OS.analyse(con, onto, rs, DI._cache["key"]) if not r["leading"]}:
            raise KeyError(key)
        OS.set_override(con, key, s.scope, actor("工艺工程师"))
        return {"ok": True}
    return _rated(run)


@router.get("/scenes")
def scenes():
    """工况场景：定义、历史样本数、对应经验、数据不足与待现场确认的事项。"""
    return _rated(lambda con, onto, rs, items: SC.overview(onto, rs, items, _assess(con, onto, rs, items)))


@router.get("/experiences/{oid}/case")
def case_record(oid: str):
    """历史案例：该轮的初始条件、动作、响应、结果，以及其他批次的相似做法。"""
    return _rated(lambda con, onto, rs, items: CA.record(con, onto, _case(items, oid), rs))


@router.post("/experiences/{oid}/induce")
def induce_case(oid: str):
    """案例 → 候选经验：至少两个参考批次有相似做法才允许。"""
    return _rated(lambda con, onto, rs, items: CA.induce(con, onto, _case(items, oid), rs, actor("工艺工程师")))


def _item(items: list[dict], oid: str) -> dict:
    i = next((i for i in items if i["id"] == oid and i["type"] == "Experience"), None)
    if i is None:
        raise KeyError(oid)
    return i


class ChooseIn(BaseModel):
    group: int


@router.post("/experiences/{oid}/differ/choose")
def choose_amount(oid: str, c: ChooseIn):
    """各批次幅度差别大时，专家选用其中一组。"""
    return _rated(lambda con, onto, rs, items: DF.choose(con, _item(items, oid), c.group, rs, actor("工艺工程师")))


@router.post("/experiences/{oid}/differ/{kind}/split")
def split_by_condition(oid: str, kind: str):
    """按稳定的工况差异分成两条草稿。"""
    return _rated(lambda con, onto, rs, items: {"created": DF.split(con, onto, _item(items, oid), kind, rs, actor("工艺工程师"), DI._cache["key"])})


@router.post("/experiences/{oid}/differ/{kind}/explain")
def explain_difference(oid: str, kind: str):
    """AI 解读：只发统计结果，结果只显示、不保存。"""
    def run(con, onto, rs, items):
        i = _item(items, oid)
        d = next((d for d in DF.analyse(onto, i, rs, DI._cache["key"]) if d["kind"] == kind), None)
        if d is None:
            raise ValueError("这条经验没有这项差异")
        return DF.explain(onto, d, i)
    return _rated(run)


_diagnosis: dict = {}                # 各阶段最近一次 AI 诊断，重启后清空


def _brief(con, onto, rs, items, block: str) -> dict:
    return ST.brief(con, onto, items, rs, block, DI._cache["key"])


@router.get("/stages/{block}/brief")
def stage_brief(block: str):
    """阶段综合分析的四份底稿，由程序统计；带上最近一次 AI 诊断。"""
    def run(con, onto, rs, items):
        b, d = _brief(con, onto, rs, items, block), _diagnosis.get(block)
        return {**b, "ai": LLM.public(), "diagnosis": d and {**d, "stale": d["sig"] != ST.signature(ST.payload(b, items))}}
    return _rated(run)


@router.get("/stages/{block}/effect")
def stage_effect(block: str):
    """效果对比：同样热值下几种做法的数值、得分和结论。只作建议。"""
    return _rated(lambda con, onto, rs, items: EF.compare(onto, items, rs, block))


@router.get("/effect-standards")
def effect_standards():
    """效果评价的标准和权重，带上各阶段的历史范围。"""
    return _rated(lambda con, onto, rs, items: EF.standards(onto, rs))


class StandardsIn(BaseModel):
    value: dict[str, dict[str, dict[str, float | None]]]


@router.put("/effect-standards")
def save_effect_standards(d: StandardsIn):
    """保存后立即生效，不用重新提取。"""
    try:
        EF.save(d.value, _onto(), actor("工艺工程师"))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"标准没有保存：{e.strerror}")
    return effect_standards()


@router.post("/stages/{block}/diagnose")
def stage_diagnose(block: str):
    """AI 综合诊断：只发底稿，结果只作建议，不改经验。"""
    def run(con, onto, rs, items):
        _diagnosis[block] = ST.diagnose(_brief(con, onto, rs, items, block), items)
        return {**_diagnosis[block], "stale": False}
    return _rated(run)


class AnswerIn(BaseModel):
    key: str = Field(max_length=80)
    text: str = Field("", max_length=500)


@router.post("/experiences/{oid}/answer")
def answer_question(oid: str, a: AnswerIn):
    return _rated(lambda con, onto, rs, items: EV.answer(con, oid, a.key, a.text, actor("工艺工程师")))


class StatusIn(BaseModel):
    status: str
    level: str | None = None            # 确认时专家给定的推荐级别（推荐 / 可选）


@router.post("/experiences/{oid}/status")
def experience_status(oid: str, s: StatusIn):
    con = _con()
    try:
        X.set_status(con, oid, s.status, user=actor("工艺工程师"), level=s.level)
        return {"ok": True}
    except KeyError:
        raise HTTPException(404, f"无此经验 {oid}")
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@router.post("/experiences/validate")
@SU.steady
def validate_experiences():
    con = _con()
    try:
        rep = VAL.validate(con, ctx["db_path"]())
        _last_report["report"] = rep
        return rep
    finally:
        con.close()


@router.post("/experiences/publish")
@SU.steady
def publish_experiences():
    con = _con()
    try:
        rep = VAL.publish(con, ctx["db_path"]())
        _last_report["report"] = rep
        return rep
    finally:
        con.close()


# ------------------------------------------------------------- 单轮提炼成经验
from ..offline import distill as DI          # noqa: E402
from ..offline import llm as LLM             # noqa: E402


class DistillIn(BaseModel):
    text: str = ""
    rule: dict = {}


@SU.steady
def _distill(sid: int, fn):
    con = _con()
    try:
        onto = _onto()
        return D.jsonable(fn(con, onto, DI.facts(con, onto, sid)))
    except KeyError:
        raise HTTPException(404, "没有这一段")
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


@router.post("/segments/{sid}/distill/summary")
def distill_summary(sid: int):
    """本轮事实 + 系统算出的规则 + 由规则写出的总结。不用大模型。"""
    return _distill(sid, lambda con, onto, f: {"facts": {k: v for k, v in f.items() if k != "_round"}, **DI.result(DI.draft(f), f), "ai": LLM.public()})


@router.get("/segments/{sid}/distill/facts")
def distill_facts(sid: int):
    """只取本轮事实（确定批次用途后刷新用），不重新生成规则。"""
    return _distill(sid, lambda con, onto, f: {k: v for k, v in f.items() if k != "_round"})


@router.post("/segments/{sid}/distill/rule")
def distill_rule(sid: int, d: DistillIn):
    """用户改过文字：大模型解析成规则，列出与当前规则的差异，由用户确认后才采用。"""
    return _distill(sid, lambda con, onto, f: DI.review(d.text, d.rule, f))


@router.post("/segments/{sid}/distill/check")
def distill_check(sid: int, d: DistillIn):
    """手工改了规则：重新校验，并按规则重写总结。"""
    return _distill(sid, lambda con, onto, f: DI.result(DI.normalize(d.rule, f), f))


@router.post("/segments/{sid}/distill/save")
def distill_save(sid: int, d: DistillIn):
    """存为历史案例（问题轮为风险经验草稿），并给出其他参考批次里有多少相似做法。"""
    def run(con, onto, f):
        it = DI.save(con, onto, f, d.rule, actor("工艺工程师"))
        s = CA.support(onto, it, DI.rounds(con, onto)) if it["type"] == "Case" else None
        return {**it, "status": "case" if s else "draft", "support": s and {k: v for k, v in s.items() if k != "rounds"}}
    return _distill(sid, run)


# ------------------------------------------------- 当前情况：可选判定量、历史轮试算
class TrialIn(BaseModel):
    block: str
    situation: dict | None = None
    expr: str | None = Field(None, max_length=2000)     # 手写表达式（条件组表示不了的）
    segment_id: int | None = None                       # 当前查看的一轮：给出每个条件的实际值
    risk: bool = False


@router.get("/situation/catalog")
def situation_catalog():
    return SI.catalog(_onto())


@router.get("/situation/values")
@SU.steady
def situation_values(block: str, segment_id: int | None = None, window_s: float | None = None):
    """同一阶段参考轮开始前各判定量的范围；给了轮的编号时带上该轮的值；给了 window_s 时只返回波动类的量，按这个统计时长。"""
    if window_s is not None and not SI.window_range()[0] <= window_s <= SI.window_range()[1]:
        raise HTTPException(400, "统计时长超出范围")
    con = _con()
    try:
        onto = _onto()
        rs = DI.rounds(con, onto)
        return D.jsonable(SI.snapshot(onto, rs, DI._cache["key"], block, segment_id, set(D.offline_config()["extract"]["usage_for_experience"]), window_s))
    finally:
        con.close()


@router.post("/situation/trial")
@SU.steady
def situation_trial(d: TrialIn):
    """在历史轮上试算：参考轮里哪些符合，问题轮（异常、停车、调整过量）里哪些符合。"""
    t = SI.clean(d.situation)
    errs = SI.problems(t, d.risk)
    if errs:
        raise HTTPException(400, "；".join(errs))
    con = _con()
    try:
        onto = _onto()
        if d.expr and not t:
            SI.check_expr(onto, d.expr)
        ec = D.offline_config()["extract"]
        skip = set(ec["exclude_round_labels"])
        allr = DI.rounds(con, onto)
        bad = {(r["batch"], r["no"]) for r, _ in X._bad_rounds(con, allr, skip) if r["block"] == d.block}      # 问题轮按整个批次找
        rs = [r for r in allr if r["block"] == d.block]
        ref = {(r["batch"], r["no"]) for r in rs if r["usage"] in ec["usage_for_experience"] and r["label"] not in skip} - bad
        out = SI.trial(onto, [r for r in rs if (r["batch"], r["no"]) in bad | ref or r["segment_id"] == d.segment_id], t, d.expr if not t else None, d.segment_id)
        group = lambda ks: [x for x in out["rounds"] if (x["batch"], x["no"]) in ks]
        return D.jsonable({"text": SI.text(t) if t or not d.expr else d.expr, "self": out["self"], "reference": group(ref), "problem": group(bad)})
    except ValueError as e:
        raise HTTPException(400, str(e))
    finally:
        con.close()


# ------------------------------------------------- AI 设置（/api/admin/ 只允许本机客户端）
class AiIn(BaseModel):
    enabled: bool = False
    base_url: str = Field("", max_length=300)
    model: str = Field("", max_length=200)
    timeout_s: float = 60
    share_stats: bool = False                           # 是否允许把差异分析的统计结果发给 AI 解读
    share_stage: bool = False                           # 是否允许把阶段综合分析的底稿发给 AI 诊断
    key: str | None = Field(None, max_length=1000)      # None 沿用已保存的，空串清除；不回显


def _ai(d: AiIn, enabled: bool) -> dict:
    try:
        return LLM.merge(enabled, d.base_url, d.model, d.timeout_s, d.key, d.share_stats, d.share_stage)
    except ValueError as e:
        raise HTTPException(400, str(e))


@router.get("/admin/ai")
def ai_get():
    return LLM.admin_view()


@router.post("/admin/ai")
def ai_save(d: AiIn):
    """保存后下一次调用即生效，不用重启。"""
    try:
        LLM.save(_ai(d, d.enabled))
    except ValueError as e:
        raise HTTPException(400, str(e))
    except OSError as e:
        raise HTTPException(500, f"设置没有保存：{e.strerror}")
    return {**LLM.admin_view(), "ai": LLM.public()}


@router.post("/admin/ai/test")
def ai_test(d: AiIn):
    """用界面上的内容（不必先保存）发一句固定的话，不带任何批次数据。"""
    c = _ai(d, True)
    t = time.monotonic()
    try:
        reply = LLM.chat("你是连接测试。", "请只回复：正常", c)
    except LLM.LLMError as e:
        return {"ok": False, "message": str(e)}
    return {"ok": True, "message": f"连接正常，用时 {time.monotonic() - t:.1f} 秒，模型回复：{reply[:40]}"}
