"""Suggestion generation and basis chain (开发说明 §9.3, §6.6, §7.5).

- §7.5 matching (engine/advice.py) picks a published experience or the default rule;
- actions follow its skeleton; target tags come from the ontology loops the
  rule/experience acts on (one row per hearth);
- the predictor checks the result against ontology constraints; on a
  predicted violation an alternative is built by type and predicted again.
"""
from __future__ import annotations

import copy
from typing import Any

import numpy as np

from ..engine import advice
from ..engine.expr import Engine, Sig
from ..ontology.model import Ontology
from ..predictor.fopdt import Action, HearthState, Prediction, Predictor, State
from .monitor import Monitor


def sig_values(eng: Engine, values: dict, expr: str, binding: dict | None = None) -> list[float]:
    r = eng.eval(expr, binding or {})
    if isinstance(r, Sig):
        return [float(values.get(k, np.nan)) for k in r.keys]
    return [float(r)]


def sig_value(eng, values, expr, binding=None, how="mean") -> float:
    v = [x for x in sig_values(eng, values, expr, binding) if not np.isnan(x)]
    if not v:
        return float("nan")
    return float(np.median(v) if how == "vote" else np.sum(v) if how == "sum" else np.mean(v))


FIRST_TEXT = {"FEED_UP": "先提量", "FUEL_UP": "先加燃料", "COT_UP": "升 COT"}


def extra_text(b, a, eng: Engine | None = None) -> str:
    """b 比 a 多限定了什么：b 里不能由 a 推出的那些条件。"""
    from ..engine.specific import implies
    from ..offline import situation as SI
    ca, cb = a.attrs.get("conditions"), b.attrs.get("conditions")
    t = SI.tree(cb)
    if not t:
        return cb or "—"
    parts = [i for i in t["items"] if not implies(ca, SI.expr(i), eng)] if t["join"] == "and" else [t]
    return "、".join(SI.text(i) for i in parts) or SI.text(t)


def compare_params(a, b) -> str:
    """a 的幅度，与 b 不同的逐项列出。"""
    from ..offline.data import offline_config
    from ..offline.distill import NAMES
    unit, out = offline_config()["extract"]["params"], []
    for k, v in (a.attrs.get("params") or {}).items():
        x, y = v.get("median"), (b.attrs.get("params", {}).get(k) or {}).get("median")
        if x is not None and x != y:
            out.append(f"{NAMES.get(k, k)} {x:g} {unit.get(k, '')}".strip() + f"（本条 {'—' if y is None else f'{y:g}'}）")
    return "，".join(out) or "数值与本条相同"


def selection(cands: list, ctx: dict, prefer: str | None, eng: Engine | None = None) -> dict | None:
    """多条已发布经验同时适用时的择优说明；cands 已按 advice.rank_key 排好。只有一条时不说明。"""
    if len(cands) < 2:
        return None
    a, b = cands[:2]
    by = advice.decided_by(a, b, ctx, prefer, eng)
    lv = lambda e: e.attrs.get("level") or e.attrs.get("level_suggested") or "未定"
    pct = lambda e: "无工况记录" if (m := advice.match(e, ctx, eng)) is None else f"{m:.0%}"
    nb = lambda e: e.attrs.get("effect", {}).get("batches", 0)
    why = {"practice": lambda: f"保持本次做法（{FIRST_TEXT.get(prefer, prefer)}）",
           "level": lambda: f"推荐级别更高（{lv(a)}；次选 {b.id} 为{lv(b)}）",
           "specific": lambda: f"适用条件更具体（比 {b.id} 多限定：{extra_text(a, b, eng)}）",
           "match": lambda: f"匹配程度更高（{pct(a)}；次选 {b.id} 为 {pct(b)}）",
           "batches": lambda: f"样本批次数更多（{nb(a)} 批；次选 {b.id} 为 {nb(b)} 批）",
           "id": lambda: f"与次选 {b.id} 各项相同，按编号先后"}[by]()
    note = None
    if by == "specific":                            # 样本少的压过样本多的，要让操作员看得到
        few = f"，但只有 {nb(a)} 批支撑（{b.id} 有 {nb(b)} 批）" if nb(a) < nb(b) else f"（{nb(a)} 批支撑）"
        note = f"条件更具体{few}；通用经验 {b.id}：{compare_params(b, a)}"
    return {"note": note, "n": len(cands), "by": by, "next": b.id, "text": f"同时适用 {len(cands)} 条已发布经验，按排序规则优先选用本条：{why}"}


class Builder:
    def __init__(self, onto: Ontology, eng: Engine, monitor: Monitor, cfg: dict, predictor: Predictor | None = None,
                 full_cfg: dict | None = None, sim_cfg: dict | None = None, profile=None):
        from ..predictor.fopdt import online_config
        from ..profiles import Profile
        self.o, self.e, self.mon, self.cfg = onto, eng, monitor, cfg
        self.full = full_cfg or online_config()
        self.profile = profile or Profile.get()          # 参数组：经验 / 规则的时间类参数按比例换算
        self.pred = predictor or Predictor(sim_cfg, self.full["predictor"])
        pc = self.full["predictor"]
        ci = pc.get("ci", {})
        self.pred_band = []                        # 置信区间：增益上下浮动各算一遍
        for sgn in (-1, 1):
            q = copy.deepcopy(pc)
            for k, f in ci.items():
                q["perturb"][k] = q["perturb"][k] * (1 + sgn * f)
            self.pred_band.append(Predictor(sim_cfg, cfg=q))
        self.conditions: dict[str, Any] = {}
        self.practice: str | None = None          # 本次投料采用的做法（骨架第一个动作），后续保持一致
        self.H = {onto[h].attrs["hearth"]: h for h in eng.hearths}

    # --------------------------------------------------------------- state
    def state(self, values: dict) -> State:
        e = self.e
        hs = {}
        for hk, h in self.H.items():
            b = {"h": h}
            hs[hk] = HearthState(
                feed_pv=sig_value(e, values, "h.feed_pv", b), feed_sp=sig_value(e, values, "h.feed_sp", b),
                qic_op=sig_value(e, values, "h.qic_op", b), cot=sig_value(e, values, "h.cot_avg", b),
                fg_p=sig_value(e, values, "h.fg_p", b, "vote"), feed_p=sig_value(e, values, "h.feed_p", b, "vote"),
                ds_total=sig_value(e, values, "h.coils.coil_ds", b, "sum"))
        return State(hs, sig_value(e, values, "FeedHeader.pressure"), sig_value(e, values, "FuelGas.hv"))

    def input_tags(self) -> set[str]:
        """生成建议、做预测要读的位号（state() 用到的各炉膛信号）。"""
        out: set[str] = set()
        for h in self.H.values():
            for expr in ("h.feed_pv", "h.feed_sp", "h.qic_op", "h.cot_avg", "h.fg_p", "h.feed_p", "h.coils.coil_ds"):
                r = self.e.eval(expr, {"h": h})
                if isinstance(r, Sig):
                    out.update(r.keys)
        return out

    def context(self, values: dict) -> dict[str, Any]:
        """匹配条件用的上下文：派生量（热值等级、负荷）由引擎在线计算。"""
        ctx = dict(getattr(self, "conditions", {}))
        for name, d in self.e.derived.items():
            if d.attrs.get("scope") in ("furnace", "global"):
                x = self.e.cur.get(f"DER:{name}@{self.e.fid}")
                if x is not None:
                    ctx[name] = x.item() if hasattr(x, "item") else x
        return ctx

    # --------------------------------------------------------------- loops
    def _hearth_of(self, dev: str) -> str | None:
        ob = self.o[dev]
        if ob.type == "Hearth":
            return ob.attrs["hearth"]
        for hk, h in self.H.items():
            if dev in self.o.coils(h):
                return hk
        return None

    def loops(self, kind: str) -> dict[str, list]:
        """回路类型 → 各炉膛的回路对象（由本体 controls 关系定位）。"""
        out: dict[str, list] = {}
        for lid in self.o.loops_of_kind(self.e.fid, kind):
            for dev in self.o.out(lid, "controls"):
                hk = self._hearth_of(dev)
                if hk:
                    out.setdefault(hk, []).append(self.o[lid])
        return out

    @staticmethod
    def _tags(lp, part: str) -> list[str]:
        t = lp.attrs.get(part)
        return t if isinstance(t, list) else [t] if t else []

    # ------------------------------------------------------------- building
    def _rule_of(self, code: str):
        r = advice.bound(self.o, code, "Rule")
        return r[0] if r else None

    def build(self, code: str, values: dict, cur_rows: list[dict], round_no: int,
              low_confidence: list[str] | None = None) -> dict:
        ob = self.o[f"SFC:{code}"]
        ctx = {**self.context(values), "round_index": round_no + 1}
        if ob.type != "LoopBlock":
            return self._step_card(code, ob)
        cands = advice.candidates(self.o, code, ctx, self.e, self.practice)
        res = advice.resolve(self.o, code, ctx, self.e, self.practice)
        if res.status != "ok":                      # 无规则 / 经验覆盖，或规则冲突：不给数值建议
            return self._no_advice(code, round_no, ctx, res)
        ch = res.choice
        picked = selection(cands, ctx, self.practice, self.e) if ch.kind == "experience" else None      # 要在下面记住做法之前算
        kept = bool(self.practice) and ch.kind == "experience" and advice.practice(ch.source) == self.practice
        if ch.kind == "experience" and self.practice is None:
            self.practice = advice.practice(ch.source)
        st = self.state(values)
        p_std = dict(ch.params)
        rule = self._rule_of(code)
        rp = dict(rule.attrs.get("params", {})) if rule else {}
        for k, v in rp.items():                        # 经验没有的参数（如 D 的 DS 步长）取默认规则
            p_std.setdefault(k, v)
        p = self.profile.scale_params(p_std)            # 快速参数组：燃料跟进延时、轮间等待等按比例换算
        acts, feed_step = self._actions(code, ob, ch.skeleton, p, st, values, rule)
        sug = {
            "step": code, "kind": "loop", "round_no": round_no + 1, "context": ctx,
            "generated_by": {"id": ch.source.id, "type": ch.source.type, "kind": ch.kind, "version": self.o.version,
                             "name": ch.source.name, "text": ch.source.attrs.get("text"),
                             "batches": (ch.source.attrs.get("effect") or {}).get("batches"),
                             "params": p_std, "ranges": {k: list(v) for k, v in ch.ranges.items()},
                             "params_used": p if self.profile.fast else None},
            "skeleton": ch.skeleton, "actions": acts, "feed_step": feed_step,
            "wait_min": p.get("wait_min"), "coverage": {"status": "ok"},
            "feed_groups": self.feed_groups(acts, values),
        }
        # 风险经验来自标准参数的历史批次：时间类按标准时间比较
        fd = p.get("fuel_delay_s")
        proposed = {"feed_step": feed_step, "fuel_ratio": p.get("fuel_ratio"),
                    "fuel_delay_s": fd / self.profile.time_scale if fd is not None else None}
        sug["risk_hits"] = [{"id": r.id, "message": r.attrs.get("message"), "trigger": r.attrs.get("trigger"),
                             "evidence": r.attrs.get("evidence")}
                            for r in advice.risk_hits(self.o, code, ctx, proposed, self.e)]
        sug["checked_by"] = sorted({g.cid for g in self.mon.groups
                                    if not self.o.out(g.cid, "bound_to") or f"SFC:{code}" in self.o.out(g.cid, "bound_to")})
        sug["practice"] = {"symbol": advice.practice(ch.source) if ch.kind == "experience" else None, "kept": kept}
        sug["selection"] = picked
        sug["option"] = self._option(ch, cands, p, feed_step)
        if low_confidence:                         # 预测置信度低：不显示预测、不做预测校验，只给规则 / 经验建议
            sug.update(prediction=None, violations=[], settle_s=None, alternative=None,
                       confidence={"level": "low", "reasons": low_confidence, "text": "预测置信度低，仅给规则建议"})
            return sug
        pr, viol = self._predict(st, acts, cur_rows, code)
        sug["prediction"], sug["violations"], sug["settle_s"] = self._with_band(pr, st, acts), viol, pr.settle_s
        sug["confidence"] = {"level": "ok", "ci": self.full["predictor"].get("ci", {})}
        sug["alternative"] = self._alternative(code, ob, ch.skeleton, p, st, values, rule, cur_rows, viol, pr) if viol else None
        if sug["alternative"]:
            sug["alternative"]["prediction"] = self._with_band(None, st, sug["alternative"]["actions"],
                                                               sug["alternative"]["prediction"])
            sug["alternative"]["feed_groups"] = self.feed_groups(sug["alternative"]["actions"], values)
        return sug

    def _no_advice(self, code: str, round_no: int, ctx: dict, res) -> dict:
        """兜底（v0.3 §3.3.5）与规则冲突（表 3-6）：不给数值建议；参照案例由会话补上。"""
        return {"step": code, "kind": "loop", "round_no": round_no + 1, "context": ctx, "generated_by": None,
                "skeleton": [], "actions": [], "feed_step": None, "wait_min": None,
                "coverage": {"status": res.status, "text": res.text,
                             "rules": [{"id": r.id, "applies": r.attrs.get("applies_text")} for r in res.rules]},
                "risk_hits": [], "checked_by": [], "practice": {"symbol": None, "kept": False}, "option": None,
                "prediction": None, "violations": [], "settle_s": None, "alternative": None, "feed_groups": []}

    def feed_groups(self, acts: list[dict], values: dict) -> list[dict]:
        """进料按 8 组（每炉膛 4 组炉管）分配：保持各组当前流量比例，组目标 = 炉膛目标 × 该组份额。"""
        out = []
        for a in acts:
            if a["role"] != "feed_sp":
                continue
            h = self.H[a["hearth"]]
            coils = self.o.coils(h)
            tags = self.e.eval("h.coils.coil_feed", {"h": h}).keys
            now = [float(values.get(t, np.nan)) for t in tags]
            tot = sum(x for x in now if not np.isnan(x))
            n = len(tags)
            for c, t, x in zip(coils, tags, now):
                share = (x / tot) if tot > 0.05 and not np.isnan(x) else 1 / n
                out.append({"hearth": a["hearth"], "coil": self.o[c].attrs.get("coil", c), "tag": t, "t_s": a["t_s"],
                            "now": None if np.isnan(x) else round(x, 2), "share": round(share, 3),
                            "target": round(a["to"] * share, 2), "delta": round(a["to"] * share - (0 if np.isnan(x) else x), 2)})
        return out

    def _with_band(self, pr: Prediction | None, st: State, acts: list[dict], d: dict | None = None) -> dict:
        """预测曲线 + 置信区间（增益上下浮动的包络）。"""
        d = d if d is not None else pr.to_dict()
        pa = self._to_pred_actions(acts, st)
        runs = [p.run(st, pa).to_dict() for p in self.pred_band]
        if not runs:
            return d
        band = {}
        for hk in d["hearths"]:
            band[hk] = {}
            for k in ("cot", "feed_p"):
                xs = [d["hearths"][hk][k]] + [r["hearths"][hk][k] for r in runs]
                band[hk][k] = [[round(min(v), 3) for v in zip(*xs)], [round(max(v), 3) for v in zip(*xs)]]
        hs = [d["header"]] + [r["header"] for r in runs]
        d["band"] = {"hearths": band, "header": [[round(min(v), 3) for v in zip(*hs)], [round(max(v), 3) for v in zip(*hs)]]}
        return d

    def _option(self, ch, cands: list, p: dict, feed_step: float | None) -> dict | None:
        """可选做法：与本建议做法（骨架）不同的下一条候选经验，最多一条，一句话说明差异。"""
        if self.full.get("option", {}).get("max", 1) < 1:
            return None
        from ..offline.data import offline_config
        say = offline_config()["extract"]["symbol_text"]
        sk = lambda s: "→".join(say.get(x, x) for x in s)
        for e in cands:
            if e.id == ch.source.id or list(e.attrs.get("skeleton", [])) == list(ch.skeleton):
                continue
            ep = {k: v.get("median") for k, v in e.attrs.get("params", {}).items()}
            diff = [f"做法“{sk(e.attrs.get('skeleton', []))}”（本建议“{sk(ch.skeleton)}”）"]
            if ep.get("feed_step") is not None and feed_step is not None and abs(ep["feed_step"] - float(p.get("feed_step", feed_step))) >= 0.05:
                diff.append(f"每轮提量 {ep['feed_step']:g} t/h（本建议 {float(p.get('feed_step', feed_step)):g}）")
            if ep.get("fuel_delay_s") is not None and ep["fuel_delay_s"] < 0:
                diff.append(f"先于提量约 {-ep['fuel_delay_s']:.0f} s 加燃料")
            lv = e.attrs.get("level") or e.attrs.get("level_suggested")
            return {"id": e.id, "level": lv, "batches": e.attrs.get("effect", {}).get("batches"),
                    "text": "；".join(diff), "full_text": e.attrs.get("text")}
        return None

    def _step_card(self, code: str, ob) -> dict:
        rule = self._rule_of(code)
        return {"step": code, "kind": "step", "round_no": None,
                "generated_by": {"id": rule.id, "type": "Rule", "kind": "rule", "version": self.o.version,
                                 "name": rule.name, "text": rule.attrs.get("action")} if rule else None,
                "text": (rule.attrs.get("action") if rule else ob.attrs["name"]),
                "hint": rule.attrs.get("hint") if rule else None,
                "confirm": ob.attrs.get("confirm"), "actions": [], "risk_hits": [], "checked_by": [],
                "prediction": None, "violations": [], "alternative": None}

    def _cot_mid(self, code: str) -> float | None:
        """本步适用的 COT 规程范围（本体约束 op=range，input 为 h.cot_avg）的中点。"""
        for cid in [x.id for x in self.o.by_type("Constraint")]:
            a = self.o[cid].attrs
            applies = [self.o[x].attrs["code"] for x in self.o.out(cid, "bound_to")]
            if a.get("op") == "range" and a.get("input", "").endswith("cot_avg") and (not applies or code in [str(x) for x in applies]):
                lo, hi = a["limit"]
                return (float(lo) + float(hi)) / 2
        return None

    def _actions(self, code, ob, skeleton, p, st: State, values, rule, steps: int = 1, gap: float = 0.0):
        c = self.cfg
        acts: list[dict] = []
        hv = st.hv
        design = float(self.e.eval("furnace.design_feed")) / max(1, len(self.H))
        rng = ob.attrs.get("range") or {}
        feed_step = 0.0
        stag = c["stagger_s"]
        if "FEED_UP" in skeleton:
            lim = rng.get("load_max", 100) / 100 * design
            fl, hl = self.loops("feed"), self.loops("heat")
            # 各炉膛各自补到负荷上限为止（两炉膛设定不一致时，落后的一侧照常提量）
            totals = {hk: min(float(p.get("feed_step", 0)), max(0.0, lim - s.feed_sp)) for hk, s in st.hearths.items()}
            feed_step = round(max(totals.values(), default=0.0), 2)
            delay = float(p.get("fuel_delay_s") or 0)
            mid = self._cot_mid(code)
            for k in range(steps):
                t0 = k * gap
                t_feed, t_fuel = (t0, t0 + delay) if delay >= 0 else (t0 - delay, t0)
                for i, hk in enumerate(sorted(st.hearths)):
                    s = st.hearths[hk]
                    per = totals[hk] / steps
                    if per <= 0:
                        continue
                    sp = s.feed_sp + per * (k + 1)
                    lp = fl[hk][0]
                    acts.append({"t_s": t_feed + i * stag, "hearth": hk, "loop": lp.id, "tags": self._tags(lp, "sp"),
                                 "symbol": "FEED_UP", "role": "feed_sp", "from": round(s.feed_sp + per * k, 2),
                                 "to": round(sp, 2), "delta": round(per, 2)})
                    dq = per * float(p.get("fuel_ratio", 0)) + float(p.get("_extra_qic", {}).get(hk, 0)) / steps
                    dev = (mid - s.cot) if mid is not None else 0.0
                    if dev < -c["drift_deadband"]:                # COT 偏高修正（经验参数之外，按本体 COT 范围中点；偏低走备选）
                        dq += c["drift_correct"] * dev / (c["cot_per_qic"] * hv) / steps
                    hlp = hl[hk][0]
                    acts.append({"t_s": t_fuel + i * stag, "hearth": hk, "loop": hlp.id, "tags": self._tags(hlp, "op"),
                                 "symbol": "FUEL_UP", "role": "qic_op", "from": round(s.qic_op + (dq * k), 2),
                                 "to": round(s.qic_op + dq * (k + 1), 2), "delta": round(dq, 2)})
        if "COT_UP" in skeleton:
            hl = self.loops("heat")
            cot_design = float(self.e.params.get("cot_design", 0))
            for i, hk in enumerate(sorted(st.hearths)):
                s = st.hearths[hk]
                if "fuel_delta" in p:
                    dq = float(p["fuel_delta"])
                else:
                    rise = min(float(p.get("cot_step", 0)), max(0.0, cot_design + c["cot_margin"] - s.cot))
                    dq = rise / (c["cot_per_qic"] * hv)
                dq = max(c["min_qic_step"], dq) if s.cot < cot_design - c["cot_margin"] else 0.0
                if dq:
                    lp = hl[hk][0]
                    acts.append({"t_s": i * stag, "hearth": hk, "loop": lp.id, "tags": self._tags(lp, "op"), "symbol": "COT_UP",
                                 "role": "qic_op", "from": round(s.qic_op, 2), "to": round(s.qic_op + dq, 2), "delta": round(dq, 2)})
        if "DS_ADJ" in skeleton or ("ds_step" in p and code == "D"):
            dl = self.loops("ds")
            for i, hk in enumerate(sorted(st.hearths)):
                s = st.hearths[hk]
                tgt_total = float(p.get("ds_ratio_target", 0)) * s.feed_pv * 1000
                n = len(dl.get(hk, []))
                drop_total = min(float(p.get("ds_step", 0)) * n, max(0.0, s.ds_total - tgt_total))
                if drop_total > n * c["ds_min_step"]:
                    for j, lp in enumerate(dl[hk]):
                        cur = float(values.get(self._tags(lp, "sp")[0], np.nan))
                        acts.append({"t_s": c["ds_after_s"] + i * stag + j, "hearth": hk, "loop": lp.id, "tags": self._tags(lp, "sp"),
                                     "symbol": "DS_ADJ", "role": "ds_sp", "from": round(cur, 1),
                                     "to": round(cur - drop_total / n, 1), "delta": round(-drop_total / n, 1)})
        # 风门是事件级操作，不随某一轮给出，由 session 按条件单独提示
        acts.sort(key=lambda a: (a["t_s"], a["hearth"]))
        return acts, feed_step

    def _to_pred_actions(self, acts: list[dict], st: State) -> list[Action]:
        out = []
        ds_tot = {hk: s.ds_total for hk, s in st.hearths.items()}
        for a in acts:
            if a["role"] in ("feed_sp", "qic_op"):
                out.append(Action(a["t_s"], a["hearth"], a["role"], a["to"]))
            elif a["role"] == "ds_sp":
                ds_tot[a["hearth"]] += a["delta"]
                out.append(Action(a["t_s"], a["hearth"], "ds_total", ds_tot[a["hearth"]]))
        return out

    def _predict(self, st, acts, cur_rows, code) -> tuple[Prediction, list[dict]]:
        pr = self.pred.run(st, self._to_pred_actions(acts, st))
        return pr, self.mon.check_prediction(pr, cur_rows, code, st.header)

    def _alternative(self, code, ob, skeleton, p, st, values, rule, cur_rows, viol, pr) -> dict | None:
        """越界备选（§9.3）：COT 偏低 → 提高燃料跟进（ΔQIC = ΔCOT/(6×HV)）；压力余量不足 → 提量 ×0.5 分两步。"""
        c = self.cfg
        kinds = {v["kind"] for v in viol}
        if "pressure" in kinds and "FEED_UP" in skeleton:
            q = dict(p, feed_step=float(p.get("feed_step", 0)) * c["two_step_factor"])   # 提量幅度 ×0.5
            acts, fs = self._actions(code, ob, skeleton, q, st, values, rule, steps=2, gap=c["two_step_gap_s"])
            note = (f"提量幅度 ×{c['two_step_factor']}（本轮 {fs:.2f} t/h），分两步执行（每步 {fs / 2:.2f} t/h，"
                    f"间隔 {c['two_step_gap_s']} s）")
        elif "cot_low" in kinds and "FEED_UP" in skeleton:
            extra: dict[str, float] = {}
            q = dict(p)
            viol2, pr2, acts, fs, sync = viol, pr, None, 0.0, False
            for _ in range(6):
                lows = [v for v in viol2 if v["kind"] == "cot_low"]
                if not lows and acts is not None:
                    break
                ends = {}
                for v in lows:
                    hk = self.o[next(g.scope for g in self.mon.groups if g.cid == v["id"] and g.label == v["group"])].attrs["hearth"]
                    end = (pr2.hearths[hk]["cot"][-1])
                    ends[hk] = float(v["bound"]) + c["cot_margin"] - end
                grew = False
                for hk, dcot in ends.items():
                    if dcot > c["cot_deadband"]:
                        extra[hk] = extra.get(hk, 0.0) + dcot / (c["cot_per_qic"] * st.hv)
                        grew = True
                if not grew and lows:                        # 稳态够了但过渡段仍下探
                    if not sync:
                        q["fuel_delay_s"], sync = 0, True       # 第二级：燃料与提量同步
                    elif q["fuel_delay_s"] == 0:
                        q["fuel_delay_s"], sync = -c["fuel_lead_s"], "lead"   # 第三级：先补燃料再提量
                    else:
                        break
                q["_extra_qic"] = extra
                acts, fs = self._actions(code, ob, skeleton, q, st, values, rule)
                pr2, viol2 = self._predict(st, acts, cur_rows, code)
            add = max(extra.values()) if extra else 0
            ratio = (float(p.get("fuel_ratio", 0)) + add / fs) if fs else None
            parts = []
            if add >= 0.005:
                parts.append(f"每炉膛 QIC 多加约 {add:.2f}%（跟进比例约 {ratio:.2f}%/(t/h)），按 ΔQIC = ΔCOT/(6×HV) 折算")
            if sync == "lead":
                parts.append(f"先加燃料、{c['fuel_lead_s']:.0f} s 后再提量")
            elif sync:
                parts.append("燃料与提量同步动作（不再延时）")
            note = "提高燃料跟进：" + "；".join(parts or ["按原比例跟进"])
            return {"note": note, "actions": acts, "feed_step": fs, "prediction": pr2.to_dict(), "violations": viol2,
                    "settle_s": pr2.settle_s}
        else:
            return None
        pr2, viol2 = self._predict(st, acts, cur_rows, code)
        return {"note": note, "actions": acts, "feed_step": fs, "prediction": pr2.to_dict(), "violations": viol2,
                "settle_s": pr2.settle_s}


# ------------------------------------------------------------------ trace
def trace(onto: Ontology, sug: dict) -> dict:
    """依据链（§6.6）：建议 → 规则 / 经验（版本）→ 证据批次与轮次 → 来源；约束 → 联锁 → 来源；风险经验 → 证据。"""
    def src(oid):
        return [{"id": s, "name": onto[s].name, **{k: v for k, v in onto[s].attrs.items() if k in ("kind", "ref", "note")}}
                for s in onto.out(oid, "derived_from") if s in onto.objects]

    g = sug.get("generated_by") or {}
    basis = None
    if g.get("id") in onto.objects:
        ob = onto[g["id"]]
        basis = {"id": ob.id, "type": ob.type, "version": onto.version, "status": ob.status, "name": ob.name,
                 "text": ob.attrs.get("text") or ob.attrs.get("action"), "evidence": ob.attrs.get("evidence", []),
                 "sources": src(ob.id), "bound_to": onto.out(ob.id, "bound_to"), "acts_on": onto.out(ob.id, "acts_on")}
    cons = []
    for cid in sug.get("checked_by", []):
        c = onto[cid]
        ilk = onto.out(cid, "implements")
        cons.append({"id": cid, "name": c.name, "limit": c.attrs.get("limit"), "op": c.attrs.get("op"),
                     "interlock": [{"id": i, "name": onto[i].name, "action": onto[i].attrs.get("action"),
                                    "sources": src(i)} for i in ilk], "sources": src(cid),
                     "inputs": onto.out(cid, "input")})
    risks = [{"id": r["id"], "message": r["message"], "evidence": r.get("evidence"),
              "sources": src(r["id"]) if r["id"] in onto.objects else []} for r in sug.get("risk_hits", [])]
    return {"basis": basis, "constraints": cons, "risks": risks}
