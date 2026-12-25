"""历史案例：某一批次某一轮实际发生的事，不是经验。

单轮提炼先存为案例；至少 min_batches 个参考批次在同样条件下有相同做法时，才能归纳为候选经验，
参数用全部支持轮统计，不用单轮的数值。案例没有确认 / 发布，不参与在线建议。
"""
from __future__ import annotations

import json
import sqlite3

from ..ontology.model import Ontology
from . import data as D
from . import evidence as E
from . import experience as X
from . import situation as SI

STATUSES = {"case", "rejected"}


def case_id(blk: str, batch: str, no: int) -> str:
    return f"CASE-{blk}-{batch}-{no}"


def migrate(con: sqlite3.Connection) -> list[str]:
    """旧版本把单轮提炼直接存成经验：没有发布的改为历史案例；已发布的保留，可在经验库撤回。"""
    out = []
    for r in con.execute("SELECT id, data_json, status FROM onto_object WHERE version=? AND type='Experience' AND status IN ('draft','confirmed','rejected') "
                         "AND json_extract(data_json, '$.attrs.origin')='round'", (X.V.WORKING,)).fetchall():
        d = json.loads(r["data_json"])
        e = d["attrs"]["evidence"][0]
        d |= {"id": case_id(d["attrs"]["bind_to"], e["batch"], e["rounds"][0]), "type": "Case"}
        for k in ("level", "level_suggested", "confirmed_by", "effect", "scope", "range", "pooled"):
            d["attrs"].pop(k, None)
        con.execute("DELETE FROM onto_object WHERE id=? AND version=?", (r["id"], X.V.WORKING))
        if not X._row(con, d["id"]):
            con.execute("INSERT INTO onto_object (id, version, type, data_json, status) VALUES (?,?,'Case',?,?)",
                        (d["id"], X.V.WORKING, json.dumps(d, ensure_ascii=False), "rejected" if r["status"] == "rejected" else "case"))
        out.append(d["id"])
    if out:
        con.commit()
    return out


def _core(r: dict) -> tuple:
    return X._core(r["skeleton"], set(D.offline_config()["extract"]["optional_symbols"]))


def support(onto: Ontology, case: dict, rounds: list[dict]) -> dict:
    """同一阶段、动作顺序相同、满足案例所写条件的参考轮。"""
    a, need = case["attrs"], D.offline_config()["extract"]["min_batches"]
    own = {(e["batch"], n) for e in a["evidence"] for n in e["rounds"]}
    opt = set(D.offline_config()["extract"]["optional_symbols"])
    core = X._core(a["skeleton"], opt)
    rs = [r for r in E.reference(rounds) if r["block"] == a["bind_to"] and _core(r) == core]
    if a.get("conditions"):
        t = SI.tree(a["conditions"])
        hit = {(x["batch"], x["no"]) for x in SI.trial(onto, rs, t, None if t else a["conditions"])["rounds"] if x["hit"]}
        rs = [r for r in rs if (r["batch"], r["no"]) in hit]
    batches = {r["batch"] for r in rs}
    others = batches - {b for b, _ in own}
    return {"rounds": rs, "batches": len(batches), "need": need, "ok": len(batches) >= need,
            "others": len(others), "list": [{"batch": r["batch"], "no": r["no"], "feed_step": r["feed_step"], "own": (r["batch"], r["no"]) in own} for r in rs]}


def record(con: sqlite3.Connection, onto: Ontology, case: dict, rounds: list[dict]) -> dict:
    """案例的完整记录：初始条件、操作动作、动态响应、操作结果，全部是该轮实测。"""
    a = case["attrs"]
    r = next(iter(E.of_item(case, rounds)), None)
    if r is None:
        raise ValueError("这一轮已不存在（边界被重新识别或修改过），案例只保留文字")
    skip = set(D.offline_config()["extract"]["exclude_log_labels"])
    lab = {x["op_log_id"]: x["label"] for x in con.execute("SELECT op_log_id, label FROM annotation WHERE op_log_id IS NOT NULL ORDER BY id")}
    say = D.offline_config()["extract"]["symbol_text"]
    import pandas as pd
    t0 = pd.Timestamp(r["start_ts"])
    ops = [{"at_s": round((pd.Timestamp(o["ts"]) - t0).total_seconds()), "tag": o["tag"], "action": say.get(o["symbol"], o["symbol"]), "old": o["old_value"], "new": o["new_value"]}
           for o in con.execute("SELECT * FROM op_log WHERE batch_id=? AND ts>=? AND ts<=? AND symbol IS NOT NULL ORDER BY ts, id",
                                (r["batch"], r["start_ts"], r["end_ts"])) if lab.get(o["id"]) not in skip]
    ini = {k: r.get(k) for k in ("load_start", "hv", "hv_level", "feed_type", "charge_type", "other_furnace", "cot_start", "cot_swing_pre", "feed_p_start", "fg_p_start")}
    s = support(onto, case, rounds)
    s.pop("rounds")
    return {"initial": ini, "ops": ops, "measured": {k: r.get(k) for k in ("feed_step", "fuel_ratio", "fuel_delay_s", "fuel_delta", "wait_min")},
            "response": E.response([r]), "result": E.result(onto, [r]), "cot_min": r["cot_min"], "support": s,
            "induced": [i["id"] for i in X.list_items(con) if case["id"] in i["attrs"].get("cases", [])], "text": a.get("text")}


def induce(con: sqlite3.Connection, onto: Ontology, case: dict, rounds: list[dict], user: str) -> dict:
    """案例 → 候选经验（草稿）。仍需专家确认、回放验证后才发布。"""
    if case["status"] != "case":
        raise ValueError("这个案例已作废")
    s = support(onto, case, rounds)
    if not s["ok"]:
        raise ValueError(f"同样条件、同样做法的参考批次只有 {s['batches']} 个，至少要 {s['need']} 个才能归纳为候选经验")
    ec, a, blk = D.offline_config()["extract"], case["attrs"], case["attrs"]["bind_to"]
    say = lambda sk: "→".join(ec["symbol_text"].get(x, x) for x in sk)
    t = SI.tree(a.get("conditions"))
    hv = SI.hv_of(t) if t else a.get("hv_level") or "不分"
    e = a["evidence"][0]
    it = X._experience(onto, ec, blk, hv, "C", 0, D.offline_config()["distill"]["level"], _core(s["rounds"][0]), s["rounds"],
                       a.get("conditions") or "", False, [], set(ec["optional_symbols"]), say)
    it["id"] = f"EXP-{blk}-C-{e['batch']}-{e['rounds'][0]}"
    if t:
        it["attrs"]["text"] = SI.head(t) + it["attrs"]["text"].split("：", 1)[1]
    have = {(r["batch"], r["no"]) for r in s["rounds"]}
    it["attrs"] |= {"origin": "case", "induced_by": user, "cases": [
        i["id"] for i in X.list_items(con) if i["type"] == "Case" and i["status"] == "case" and i["attrs"]["bind_to"] == blk
        and (i["id"] == case["id"] or any((v["batch"], n) in have for v in i["attrs"]["evidence"] for n in v["rounds"]))]}
    old = X._row(con, it["id"])
    if old and old["status"] in ("confirmed", "published"):
        raise ValueError(f"已归纳为经验 {it['id']}，且已确认或已发布。要重做，请先到经验库驳回它")
    con.execute("DELETE FROM onto_object WHERE id=? AND version=?", (it["id"], X.V.WORKING))
    con.execute("INSERT INTO onto_object (id, version, type, data_json, status) VALUES (?,?,?,?,'draft')",
                (it["id"], X.V.WORKING, it["type"], json.dumps(it, ensure_ascii=False)))
    con.commit()
    return {**it, "status": "draft"}
