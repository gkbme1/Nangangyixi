"""Experience extraction (开发说明 §8.5, 概要设计 v0.3 §3.2.7): “先比骨架、再看参数”.

Only rounds of batches the expert marked as *reference* are used. Rounds of
every loop block are grouped by action skeleton; each class with enough
support becomes an Experience whose parameters are the median and common
range (p25～p75) across batches (each batch counts once), layered by working condition (heating
value first, then charge type / other furnace / feed when samples allow).
The effect evaluation is shown only and does not decide anything. The system
suggests a level (most common skeleton → 推荐, others → 可选); the expert sets
the level when confirming. Abnormal batches with a verified reason, and rounds
labelled 调整过量 / 调整不足, are turned into RiskPatterns.

Results are stored as ontology objects in version ``working`` with status
``draft``; confirmed ones are published with the next ontology version.

    python -m backend.offline.experience extract
"""
from __future__ import annotations

import argparse
import json
import math
import sqlite3
from collections import defaultdict

import numpy as np

from ..ontology import versions as V
from ..ontology.model import Ontology
from . import data as D

HV_CODE = {"低": "L", "正常": "N", "高": "H"}


def _stats(vals: list[float]) -> dict | None:
    v = [x for x in vals if x is not None and not (isinstance(x, float) and math.isnan(x))]
    if not v:
        return None
    a = np.array(v, dtype=float)
    r = lambda x: round(float(x), 2)
    return {"median": r(np.median(a)), "p25": r(np.percentile(a, 25)), "p75": r(np.percentile(a, 75)), "n": len(v)}


def batch_stats(rs: list[dict], p: str) -> dict | None:
    """每个批次先取自己的中位数，再在批次之间统计：小步提量的批次轮数多，按轮统计会占便宜。n 仍是轮数。"""
    by: dict[str, list[float]] = defaultdict(list)
    for r in rs:
        if (v := r.get(p)) is not None and v == v:
            by[r["batch"]].append(float(v))
    s = _stats([float(np.median(v)) for v in by.values()])
    return s and {**s, "n": sum(map(len, by.values())), "batches": len(by)}


def _counted(rs: list[dict]) -> list[dict]:
    """参数统计用的轮：不计每批次块内最后一轮的零头；剩下太少时全部用上。"""
    base = [r for r in rs if not r.get("last_in_block")] if D.offline_config()["extract"].get("params_skip_last_round") else rs
    return base if len(base) >= min(3, len(rs)) else rs


def amount_key(rs: list[dict]) -> str:
    return "fuel_delta" if all(abs(r.get("feed_step") or 0) < 1e-6 for r in _counted(rs)) else "feed_step"      # 不提量的阶段（升 COT）看 QIC


def params_of(rs: list[dict]) -> dict:
    heat = amount_key(rs) == "fuel_delta"
    skip = ("feed_step", "fuel_ratio", "fuel_delay_s") if heat else ("fuel_delta",)
    return {p: {**st, "unit": u} for p, u in D.offline_config()["extract"]["params"].items() if p not in skip and (st := batch_stats(_counted(rs), p))}


def amounts(rs: list[dict], k: str) -> dict[str, float]:
    """每个批次的每轮幅度。"""
    return {b: s["median"] for b in {r["batch"] for r in rs} if (s := batch_stats([r for r in _counted(rs) if r["batch"] == b], k))}


def amount_groups(rs: list[dict]) -> list[list[dict]]:
    """各批次的幅度差得多时分成大步、小步两组（在相差最大处分开）；差得不多时只有一组。批次多的在前，一样多时小步在前。"""
    from . import scope
    k, gap = amount_key(rs), scope.cfg()["differ"]["gap"]
    by = amounts(rs, k)
    v = sorted(set(by.values()))
    cut = max(range(1, len(v)), key=lambda i: (v[i] - v[i - 1]) / max(abs(v[i]), 1e-9), default=None)
    if cut is None or (v[cut] - v[cut - 1]) / max(abs(v[cut]), 1e-9) <= gap:
        return [rs]
    low = {b for b, x in by.items() if x < v[cut]}
    parts = [[r for r in rs if r["batch"] in low], [r for r in rs if r["batch"] in by and r["batch"] not in low]]
    return sorted(parts, key=lambda p: -len({r["batch"] for r in p}))


def span(xs: list[float], unit: str = "") -> str:
    lo, hi = min(xs), max(xs)
    return (f"{lo:g}" if lo == hi else f"{lo:g}～{hi:g}") + (f" {unit}" if unit else "")


def _core(skel: list[str], optional: set[str]) -> tuple[str, ...]:
    out: list[str] = []
    for s in skel:
        if s in optional:
            continue
        if not out or out[-1] != s:
            out.append(s)
    return tuple(out)


def all_rounds(con: sqlite3.Connection, onto: Ontology) -> list[dict]:
    rows = []
    for b in con.execute("SELECT id FROM batch ORDER BY start_ts"):
        rows.extend(D.round_features(con, b["id"], onto))
    from . import scope
    return scope.annotate(con, onto, rows)


def _loop_kinds(onto: Ontology, skeleton: list[str]) -> list[str]:
    kinds = []
    for s in skeleton:
        for r in onto.meta.get("symbols", []):
            if r["symbol"] == s and r["loop_kind"] not in kinds:
                kinds.append(r["loop_kind"])
    return kinds


def _fmt(st: dict | None, nd=1) -> str:
    return "—" if not st else f"{st['median']:.{nd}f}"


def _iqr(st: dict | None, nd=1) -> str:
    return "—" if not st else f"{st['p25']:.{nd}f}～{st['p75']:.{nd}f}"


def _bad_rounds(con: sqlite3.Connection, rounds: list[dict], skip_labels: set[str]) -> list[tuple[dict, dict]]:
    """问题轮：标为调整过量/不足的轮；专家确定为异常批次（原因已核实）中，COT 最低点所在的一轮或停车所在（最后）一轮。"""
    risk_usage = set(D.offline_config()["extract"]["usage_for_risk"])
    out = []
    by_batch: dict[str, list[dict]] = defaultdict(list)
    for r in rounds:
        by_batch[r["batch"]].append(r)
        if r["label"] in skip_labels and r.get("usage") in risk_usage | {"reference"}:
            out.append((r, {"kind": "label", "reason": r.get("usage_reason")}))
    for bid, rs in by_batch.items():
        res = rs[0]["result"]
        if rs[0].get("usage") not in risk_usage or not rs[0].get("usage_reason"):
            continue                                     # 只用专家核实过原因的异常批次
        if any(r["label"] in skip_labels for r in rs):
            continue
        b = dict(con.execute("SELECT * FROM batch WHERE id=?", (bid,)).fetchone())
        if res == "trip":
            trip = con.execute("SELECT * FROM trip_event WHERE batch_id=? AND first_out=1", (bid,)).fetchone()
            out.append((max(rs, key=lambda r: r["start_ts"]), {"kind": "trip", "trip": dict(trip) if trip else {}, "batch": b,
                                                                "reason": rs[0]["usage_reason"]}))
        else:
            out.append((min(rs, key=lambda r: r["cot_min"] if r["cot_min"] is not None else 1e9),
                        {"kind": "abnormal", "batch": b, "reason": rs[0]["usage_reason"]}))   # COT 最低点所在的一轮
    return out


def _sources(onto, cfg, blk) -> list[str]:
    """经验的来源：操作记录 + 同一步默认规则的来源（本体 derived_from）。"""
    rules = [r for r in onto.inn(f"SFC:{blk}", "bound_to") if onto[r].type == "Rule"] if f"SFC:{blk}" in onto.objects else []
    out = list(cfg.get("sources", []))
    for r in rules:
        out += [s for s in onto.out(r, "derived_from") if s not in out]
    return out


def _scope(cfg, rs) -> dict:
    """证据覆盖的工况：每个维度出现过的取值及批次数。"""
    out = {}
    for k in cfg.get("scope_keys", []):
        cnt: dict[str, set] = defaultdict(set)
        for r in rs:
            if r.get(k) is not None:
                cnt[str(r[k])].add(r["batch"])
        out[k] = {v: len(b) for v, b in sorted(cnt.items())}
    return out


def level_text(text: str, level: str, cfg: dict | None = None) -> str:
    lv = (cfg or D.offline_config()["extract"])["levels"]
    for w in list(lv.values()) + ["另一种做法"]:
        text = text.replace(w, lv[level])
    return text


def pooled_text(pooled, hv: str, cfg: dict) -> str:
    return pooled if isinstance(pooled, str) else ((cfg["pooled_all_note"] if hv == "不分" else cfg["pooled_note"].format(hv=hv)) if pooled else "")


def practice_text(blk: str, hv: str, skeleton: list[str], rs: list[dict], params: dict, parts: list[list[dict]], note: dict, level: str, by: str | None = None) -> str:
    """单轮做法的模板文字。parts：按幅度分的组，第一组是取值所用的；by：由哪位专家选定。"""
    from . import scope
    cfg = D.offline_config()["extract"]
    tpl, say = cfg["templates"], lambda sk: "→".join(cfg["symbol_text"].get(s, s) for s in sk)
    k = amount_key(rs)
    fd = params.get("fuel_delay_s")
    vals = dict(block=blk, hv=hv, skeleton=say(skeleton), n_batches=len({r["batch"] for r in rs}), n_rounds=len(rs), alternatives=note["alternatives"], pooled=note["pooled"],
                feed_step=_fmt(params.get("feed_step")), feed_step_iqr=_iqr(params.get("feed_step")),
                fuel_ratio=_fmt(params.get("fuel_ratio")), fuel_delay_s=_fmt(fd, 0),
                fuel_lead_s=f"{-fd['median']:.0f}" if fd else "—",
                fuel_delta=_fmt(params.get("fuel_delta")), fuel_delta_iqr=_iqr(params.get("fuel_delta")),
                wait_min=_fmt(params.get("wait_min")), settle_min=f"{_stats([r['settle_min'] for r in rs])['median']:.1f}")
    # 先提燃料：文本按“先于提量”描述
    t = tpl["recommended_heat_only"] if k == "fuel_delta" else tpl["alternative"] if fd and fd["median"] < 0 else tpl["recommended"]
    split = "" if len(parts) < 2 else scope.cfg()["differ"]["texts"]["chosen" if by else "split"].format(
        n=len({r["batch"] for r in parts[0]}), m=len({r["batch"] for r in parts[1]}), by=by,
        other=span(list(amounts(parts[1], k).values()), cfg["params"][k].split("/炉膛")[0]))
    return level_text("".join(line.strip() for line in t.format(**vals).splitlines()) + split, level, cfg)


def expert_params(new: dict, stat: dict, user: str) -> dict:
    """专家选定的数值：标明来源，并保留系统原来的统计值。"""
    return {k: {**v, "expert": True, "by": user, "stat": {x: stat.get(k, v)[x] for x in ("median", "p25", "p75")}} for k, v in new.items()}


def _experience(onto, cfg, blk, hv, code, ci, level, core, rs, cond, pooled, others, say, chosen: dict | None = None) -> dict:
    """chosen：{经验编号: 专家选定的幅度组}，重新提取时沿用。"""
    oid = f"EXP-{blk}-{code}-{ci + 1}"
    nb = len({r["batch"] for r in rs})
    parts = amount_groups(rs)                     # 各批次幅度差得多时不混在一起取中位数：取批次多的一组，其余写明，由专家选
    params, pick = params_of(parts[0]), (chosen or {}).get(oid)
    if pick and len(parts) > 1:
        k, stat = amount_key(rs), params
        parts.sort(key=lambda p: batch_stats(p, k)["median"], reverse=pick["side"] == "high")
        params = expert_params(params_of(parts[0]), stat, pick["by"])
    else:
        pick = None
    aux = [s for r in rs for s in r["practice"][len(r["core"]):]]
    skeleton = list(core) + [s for s in sorted(set(aux)) if aux.count(s) * 2 >= len(rs)]       # 只有单轮级的伴随动作；风门这类事件级操作另成一条
    effect = {"cot_drop_max": _stats([r["cot_drop_max"] for r in rs])["median"],
              "settle_min": _stats([r["settle_min"] for r in rs])["median"],
              "fg_margin_min": (_stats([r["fg_margin_min"] for r in rs]) or {}).get("median"),
              "rounds": len(rs), "batches": nb}
    ev: dict[str, list[int]] = defaultdict(list)
    for r in sorted(rs, key=lambda r: (r["batch"], r["no"])):
        ev[r["batch"]].append(r["no"])
    note = {"pooled": pooled_text(pooled, hv, cfg), "alternatives": "".join(
        cfg["templates"]["alternatives_note"].format(k=len({r["batch"] for r in c[1]}), skeleton=say(c[0])) for c in others)}
    return {
        "id": oid, "type": "Experience", "name": f"{blk} 热值{hv}：{say(skeleton)}",
        "attrs": {"bind_to": blk, "level_suggested": level, "level": None, "acts_on": _loop_kinds(onto, skeleton),
                  "conditions": cond, "scope": _scope(cfg, rs), "range": _range(cfg, rs),
                  "hv_level": hv, "pooled": bool(pooled), "skeleton": skeleton, "params": params, "effect": effect,
                  "evidence": [{"batch": b, "rounds": n} for b, n in ev.items()], "note": note, **({"chosen": pick} if pick else {}),
                  "text": practice_text(blk, hv, skeleton, rs, params, parts, note, level, pick and pick["by"]),
                  "sources": _sources(onto, cfg, blk), "extracted_from": onto.version}}


def _range(cfg: dict, rs: list[dict]) -> dict:
    """已确认范围：证据轮覆盖的数值范围（如热值）加一点余量；在线超出则该经验不覆盖当前状态（v0.3 表 3-6）。"""
    out = {}
    for k, m in (cfg.get("range_margin") or {}).items():
        xs = [float(r[k]) for r in rs if r.get(k) is not None]
        if xs:
            out[k] = [round(min(xs) - m, 3), round(max(xs) + m, 3)]
    return out


def extract(con: sqlite3.Connection, onto: Ontology | None = None) -> dict:
    cfg = D.offline_config()["extract"]
    onto = onto or V.load_version(con)
    rounds = all_rounds(con, onto)
    skip_labels = set(cfg["exclude_round_labels"])
    sym_text = cfg["symbol_text"]
    tpl = cfg["templates"]
    say = lambda sk: "→".join(sym_text.get(s, s) for s in sk)
    use = set(cfg["usage_for_experience"])
    good = [r for r in rounds if r.get("usage") in use and r["label"] not in skip_labels and r["core"]]

    items: list[dict] = []
    chosen = {i["id"]: i["attrs"]["chosen"] for i in list_items(con) if i["attrs"].get("chosen")}
    HV_ALL = ["低", "正常", "高"]
    # 1) 骨架聚类：同一循环块内骨架完全相同为一类（不分热值）
    classes: dict[tuple, list[dict]] = defaultdict(list)
    for r in good:
        classes[(r["block"], r["core"])].append(r)
    nbat = lambda rs: len({r["batch"] for r in rs})
    ok = lambda rs: nbat(rs) >= cfg["min_batches"] and len(rs) >= cfg["min_rounds"]
    blocks = sorted({b for b, _ in classes})
    for blk in blocks:
        cls = sorted([(core, rs) for (b, core), rs in classes.items() if b == blk and ok(rs)],
                     key=lambda c: (-nbat(c[1]), -len(c[1])))
        ob = onto.get(f"SFC:{blk}")
        rng = (ob.attrs.get("range") if ob else None) or {}
        load_cond = f" and {rng.get('load_min', 0)} <= load_pct < {rng['load_max']}" if rng.get("load_max") else ""
        lv_names = list(cfg["levels"])
        for ci, (core, rs) in enumerate(cls):
            level = lv_names[0] if ci == 0 else lv_names[1]          # 系统初值：最常见的骨架 → 推荐，其余 → 可选
            # 2) 参数按热值分层：样本够的层单独成经验；其余热值合并统计
            layers = [(hv, [r for r in rs if r["hv_level"] == hv]) for hv in HV_ALL]
            layers = [(hv, lr) for hv, lr in layers if lr and ok(lr)]
            by = cfg.get("layer_by", ["hv_level"])
            if "hv_level" not in by:                                 # 提炼设置里选了不按热值分
                layers = []
            rest = [hv for hv in HV_ALL if hv not in {h for h, _ in layers}]
            groups = [(hv, HV_CODE[hv], f"hv_level == '{hv}'", lr, False) for hv, lr in layers]
            if rest == HV_ALL:
                groups.append(("不分", "P", "", rs, True if "hv_level" in by else cfg.get("pooled_off_note", "（按提炼设置，参数不分热值统计）")))   # 各热值都不够：不分热值
            elif rest:
                cond = " or ".join(f"hv_level == '{h}'" for h in rest)
                groups.append(("/".join(rest), "P", f"({cond})" if len(rest) > 1 else cond, rs, True))
            for dim in [k for k in by if k != "hv_level"]:
                groups = _split(groups, dim, ok, cfg)
            for hv, code, cond, grs, pooled in groups:
                full = (cond + load_cond) if cond else load_cond.removeprefix(" and ")
                items.append(_experience(onto, cfg, blk, hv, code, ci, level, core, grs, full, pooled,
                                         cls[1:] if ci == 0 else [], say, chosen))
    # ---- 风险经验
    limits: dict[str, float] = {}
    for r in good:
        if r["feed_up"]:
            limits[r["block"]] = max(limits.get(r["block"], 0.0), r["feed_up"])
    n_risk: dict[str, int] = defaultdict(int)
    for r, info in _bad_rounds(con, rounds, skip_labels):
        blk, fs = r["block"], r["feed_up"]
        lim = limits.get(blk)
        if lim is None or fs is None or fs <= lim:
            continue                                         # 问题不是提量过大引起的，不生成提量类风险
        thr = round(math.floor(lim * 10) / 10 + 0.05, 2) if lim else lim
        trig = f"proposed.feed_step > {thr:g}"
        if r["hv_level"] != "正常":
            trig = f"hv_level == '{r['hv_level']}' and " + trig
        if info["kind"] == "trip":
            t = info["trip"]
            msg = tpl["risk_trip"].format(feed_step=f"{fs:.1f}", limit=f"{lim:.1f}", cause=t.get("name", "联锁"),
                                          scope={"full": "全炉", "partial": "部分"}.get(t.get("kind"), ""))
        else:
            st = json.loads((info.get("batch") or {}).get("stats_json") or "{}")
            msg = tpl["risk_abnormal"].format(feed_step=f"{fs:.1f}", limit=f"{lim:.1f}", cot_min=st.get("cot_min", "—"))
        if info.get("reason"):
            msg += tpl["risk_reason"].format(reason=info["reason"].rstrip("。"))
        n_risk[blk] += 1
        items.append({
            "id": f"RISK-{blk}-{n_risk[blk]:03d}", "type": "RiskPattern", "name": f"{blk} 单轮提量过大",
            "attrs": {"bind_to": blk, "acts_on": ["feed"], "trigger": trig, "message": msg,
                      "observed": {"feed_step": fs, "cot_drop_max": r["cot_drop_max"], "fg_margin_min": r["fg_margin_min"],
                                   "result": r["result"]},
                      "evidence": [{"batch": r["batch"], "rounds": [r["no"]]}], "sources": _sources(onto, cfg, blk),
                      "extracted_from": onto.version}})
    from . import judge, ops, scope
    items += judge.items(onto, good, lambda r: r["core"], lambda b: _sources(onto, cfg, b))
    items += ops.items(onto, scope.analyse(con, onto, rounds), lambda b: _sources(onto, cfg, b))
    return save_drafts(con, items)


def _split(groups: list, dim: str, ok, cfg) -> list:
    """次要工况维度分层：至少两个取值样本都够时才分；样本不足的取值合并，用本层全部样本统计。"""
    out = []
    for hv, code, cond, grs, pooled in groups:
        vals = sorted({r[dim] for r in grs if r.get(dim) is not None})
        nb = cfg.get("layer_min_batches", 0)
        okv = [v for v in vals if ok([r for r in grs if r.get(dim) == v])
               and len({r["batch"] for r in grs if r.get(dim) == v}) >= nb]
        if len(okv) < 2:
            out.append((hv, code, cond, grs, pooled))
            continue
        j = lambda c: f"{cond} and {c}" if cond else c
        for k, v in enumerate(okv):
            out.append((f"{hv}，{v}", f"{code}{k + 1}", j(f"{dim} == '{v}'"), [r for r in grs if r.get(dim) == v], pooled))
        rest = [v for v in vals if v not in okv]
        if rest:
            c = " or ".join(f"{dim} == '{v}'" for v in rest)
            out.append((f"{hv}，{'/'.join(rest)}", f"{code}0", j(f"({c})" if len(rest) > 1 else c), grs,
                        cfg["pooled_cond_note"].format(value="/".join(rest))))
    return out


# ------------------------------------------------------------------ storage
def _row(con, oid):
    return con.execute("SELECT * FROM onto_object WHERE id=? AND version=?", (oid, V.WORKING)).fetchone()


def save_drafts(con: sqlite3.Connection, items: list[dict]) -> dict:
    """新提取结果替换旧草稿；已确认 / 已发布 / 驳回的同编号条目保留不动。"""
    ans = {r["id"]: json.loads(r["a"]) for r in con.execute(                      # 专家已经写的意见带到新草稿
        "SELECT id, json_extract(data_json, '$.attrs.answers') a FROM onto_object WHERE version=? AND status IN ('draft', 'fact')", (V.WORKING,)) if r["a"]}
    # 专家给定过触发条件的操作经验保留；作用范围已改掉的除外
    con.execute("DELETE FROM onto_object WHERE version=? AND type='OpExperience' AND status IN ('draft', 'fact') "
                "AND (json_extract(data_json, '$.attrs.trigger_by') IS NULL OR id || json_extract(data_json, '$.attrs.op_scope') NOT IN (%s))"
                % ",".join("?" * len(items)), (V.WORKING, *(i["id"] + str(i["attrs"].get("op_scope")) for i in items)))
    con.execute("DELETE FROM onto_object WHERE version=? AND status='draft' AND type != 'OpExperience' "
                "AND COALESCE(json_extract(data_json, '$.attrs.origin'), '') NOT IN ('round', 'case', 'diff')", (V.WORKING,))      # 单轮提炼、由案例归纳的草稿不受影响
    created, kept = [], []
    for it in items:
        if _row(con, it["id"]):
            kept.append(it["id"])
            continue
        status = it.pop("status", "draft")
        if it["id"] in ans:
            it["attrs"]["answers"] = ans[it["id"]]
        con.execute("INSERT INTO onto_object (id, version, type, data_json, status) VALUES (?,?,?,?,?)",
                    (it["id"], V.WORKING, it["type"], json.dumps(it, ensure_ascii=False), status))
        created.append(it["id"])
    con.commit()
    return {"created": created, "kept": kept}


def list_items(con: sqlite3.Connection) -> list[dict]:
    out = []
    for r in con.execute("SELECT data_json, status FROM onto_object WHERE version=? ORDER BY type, id", (V.WORKING,)):
        d = json.loads(r["data_json"])
        d["status"] = r["status"]
        out.append(d)
    return out


EDITABLE = {"params", "text", "conditions", "trigger", "message", "skeleton", "name", "level", "auxiliary"}
STATUSES = {"draft", "confirmed", "rejected"}


def patch(con: sqlite3.Connection, oid: str, fn) -> dict:
    """改经验库里的一条（不影响已发布版本）。"""
    r = _row(con, oid)
    if not r:
        raise KeyError(oid)
    d = json.loads(r["data_json"])
    fn(d)
    con.execute("UPDATE onto_object SET data_json=? WHERE id=? AND version=?", (json.dumps(d, ensure_ascii=False), oid, V.WORKING))
    con.commit()
    return d


def _params(old: dict, new: dict, user: str | None) -> dict:
    """数值来源：专家改过或勾选确认的为“专家确认值”，保留原统计值；改回统计值且不勾选则恢复为统计来源。"""
    if not isinstance(new, dict) or set(new) - set(old):
        raise ValueError("参数只能修改已有的几项")
    out = {}
    for k, o in old.items():
        n = new.get(k) or {}
        st = o.get("stat") or {x: o.get(x) for x in ("median", "p25", "p75")}
        v = {}
        for x in ("median", "p25", "p75"):
            y = n.get(x, o.get(x))
            if isinstance(y, bool) or not isinstance(y, (int, float)) or not math.isfinite(y):
                raise ValueError("参数要填数字")
            v[x] = y
        if not v["p25"] <= v["p75"]:
            raise ValueError("常见范围的下限要小于上限")
        base = {x: y for x, y in o.items() if x not in ("stat", "expert", "by")} | v
        moved = any(v[x] != st[x] for x in v)
        expert = moved or bool(n.get("expert", o.get("expert")))
        out[k] = base | ({"stat": st, "expert": True, "by": user if moved or not o.get("expert") else o.get("by")} if expert else {})
    return out


def update(con: sqlite3.Connection, oid: str, changes: dict, user: str | None = None) -> dict:
    r = _row(con, oid)
    if not r:
        raise KeyError(oid)
    if r["status"] == "published":
        raise ValueError("已发布的经验不能直接修改：请先驳回，再重新提取或新建")
    d = json.loads(r["data_json"])
    changes = dict(changes)
    if d["type"] == "Case":
        if set(changes) - {"text"}:
            raise ValueError("历史案例是实际发生的记录，只能改文字说明；要改条件，请回到批次详情重新提炼这一轮")
    if "bound" in changes:
        from . import judge
        if d["type"] != "StateJudgement":
            raise ValueError("只有动态判断型经验有界限")
        b = changes.pop("bound")
        if isinstance(b, bool) or not isinstance(b, (int, float)):
            raise ValueError("界限要填数字")
        judge.set_bound(d["attrs"], b, user)
    if "auxiliary" in changes:                      # 辅助条件：逐条存，在线只影响匹配程度
        from . import situation as SI
        t = SI.clean(changes["auxiliary"])
        if errs := SI.problems(t):
            raise ValueError("；".join(errs))
        if d["type"] != "Experience":
            raise ValueError("只有操作经验有辅助条件")
        parts = ([] if not t else t["items"] if t["join"] == "and" else [t])
        changes["auxiliary"] = [SI.expr({"join": "and", "items": [x]}) for x in parts]
    if "params" in changes:
        changes["params"] = _params(d["attrs"].get("params") or {}, changes["params"], user)
    status = r["status"]
    if d["type"] == "OpExperience":
        from . import ops, situation as SI
        if set(changes) - {"situation", "trigger", "text", "name"}:
            raise ValueError("操作经验只能改触发条件和文字；作用范围在“操作作用范围”表里改")
        if "situation" in changes or "trigger" in changes:
            t = SI.clean(changes.pop("situation", None))
            if errs := SI.problems(t):
                raise ValueError("；".join(errs))
            status = ops.retrigger(d, changes.pop("trigger", None) or SI.expr(t), user)
    if "situation" in changes:                      # 页面的条件组 → 表达式；单轮总结开头的情况一并改写
        from . import situation as SI
        t, risk, field = SI.clean(changes.pop("situation")), d["type"] == "RiskPattern", "trigger" if d["type"] == "RiskPattern" else "conditions"
        errs = SI.problems(t, risk)
        if risk and not any(SI.quantities()[x["q"]].get("risk") for x in SI.leaves(t)):
            errs.append("风险经验的触发条件里要有本次建议的幅度（如“本次每轮提量”），否则与操作无关")
        if errs:
            raise ValueError("；".join(errs))
        old = SI.tree(d["attrs"].get(field))
        changes[field] = SI.expr(t)
        if not risk:
            d["attrs"]["hv_level"] = SI.hv_of(t)
            txt = changes.get("text") or d["attrs"].get("text") or ""
            was = next((h for h in (SI.head(old), SI.head(old, window=False)) if txt.startswith(h)), None) if old else None
            if was:
                changes["text"] = SI.head(t) + txt[len(was):]
    bad = set(changes) - EDITABLE
    if bad:
        raise ValueError(f"不可编辑的字段 {sorted(bad)}")
    if "level" in changes and changes["level"] not in D.offline_config()["extract"]["levels"]:
        raise ValueError(f"推荐级别只能是 {list(D.offline_config()['extract']['levels'])}")
    for k, v in changes.items():
        if k == "level" and d["type"] == "Experience":
            d["attrs"]["text"] = level_text(d["attrs"]["text"], v)
        if k == "name":
            d["name"] = v
        else:
            d["attrs"][k] = v
    d["attrs"]["edited"] = True
    con.execute("UPDATE onto_object SET data_json=?, status=? WHERE id=? AND version=?", (json.dumps(d, ensure_ascii=False), status, oid, V.WORKING))
    con.commit()
    return d


def set_status(con: sqlite3.Connection, oid: str, status: str, user: str = "工艺工程师", level: str | None = None) -> None:
    """确认经验时由专家给定推荐级别（推荐 / 可选），不给则采用系统初值。"""
    r = _row(con, oid)
    if not r:
        raise KeyError(oid)
    if r["type"] == "Case":
        from . import cases
        if status not in cases.STATUSES:
            raise ValueError("历史案例不能直接确认为经验：要有至少两个批次的相似做法，先归纳为候选经验")
    elif status not in STATUSES:
        raise ValueError(f"状态只能是 {sorted(STATUSES)}（发布请用“回放验证并发布”）")
    if r["status"] == "published" and status != "rejected":
        raise ValueError("已发布的经验只能驳回（下一版本不再携带）")
    d = json.loads(r["data_json"])
    d["attrs"]["confirmed_by" if status == "confirmed" else "status_by"] = user
    if d["type"] == "OpExperience":
        from . import ops
        why = ops.confirm_problem(d, D.offline_config()["extract"]["min_batches"])
        if why and status == "confirmed":
            raise ValueError(why)
        status = "fact" if why and status == "draft" else status
    if status == "confirmed" and d["type"] == "Experience":
        need, nb = D.offline_config()["extract"]["min_batches"], len({e["batch"] for e in d["attrs"].get("evidence", [])})
        if nb < need:
            raise ValueError(f"只有 {nb} 个批次的证据，至少要 {need} 个批次有相似做法才能确认为经验")
        lv = level or d["attrs"].get("level") or d["attrs"].get("level_suggested")
        if lv not in D.offline_config()["extract"]["levels"]:
            raise ValueError(f"推荐级别只能是 {list(D.offline_config()['extract']['levels'])}")
        d["attrs"]["level"] = lv
        d["attrs"]["text"] = level_text(d["attrs"]["text"], lv)
    con.execute("UPDATE onto_object SET status=?, data_json=? WHERE id=? AND version=?",
                (status, json.dumps(d, ensure_ascii=False), oid, V.WORKING))
    con.commit()


def main(argv=None):
    from ..store import db as store
    ap = argparse.ArgumentParser()
    ap.add_argument("cmd", choices=["extract", "list"])
    ap.add_argument("--db")
    a = ap.parse_args(argv)
    con = store.connect(a.db)
    if a.cmd == "extract":
        print(extract(con))
    for it in list_items(con):
        at = it["attrs"]
        print(f"[{it['status']:9s}] {it['id']:14s} {at.get('text') or at.get('message')}")


if __name__ == "__main__":
    main()
