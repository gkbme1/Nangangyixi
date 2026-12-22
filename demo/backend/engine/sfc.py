"""SFC runner (开发说明 §7.2, §7.3): turns per-second criterion results and
operation events into step / loop-block / round segments. Used unchanged for
offline batch recognition and for online navigation.

Per second the caller does: ``on_op(...)`` for every operation of that second,
then ``engine.tick(...)``, then ``runner.tick()``.
"""
from __future__ import annotations

from dataclasses import dataclass, field, asdict
from typing import Any

from ..ontology.model import Ontology
from .expr import Engine, Held


@dataclass
class Seg:
    kind: str                      # step / loop / round
    code: str                      # 13, A, A#3 ...
    start: float
    end: float | None = None
    parent: str | None = None
    instance_of: str = ""
    note: str = ""

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class OpEvent:
    t: float
    tag: str
    loop: str | None
    kind: str | None
    symbol: str | None
    stage: str | None
    round: str | None              # 所属轮；None 表示不在轮内
    role: str = ""                 # leading / in_round / between / pre_steady / step / other


class SymbolMapper:
    """日志位号 → 回路 → 动作符号（§7.2 表）。只用本体中的回路定义，不写死位号。"""

    def __init__(self, onto: Ontology, furnace_id: str):
        self.rules = onto.meta.get("symbols", [])
        self.tag_loop: dict[str, tuple[str, str]] = {}
        scope = {furnace_id, *onto.hearths(furnace_id)}
        scope |= {c for h in onto.hearths(furnace_id) for c in onto.coils(h)}
        for lp in onto.by_type("ControlLoop"):
            if not set(onto.out(lp.id, "controls")) & scope:
                continue
            for part in ("sp", "op"):
                tags = lp.attrs.get(part)
                for t in tags if isinstance(tags, list) else ([tags] if tags else []):
                    self.tag_loop[t] = (lp.id, lp.attrs["kind"])

    def map(self, tag: str, old: Any, new: Any, block: str | None) -> tuple[str | None, str | None, str | None]:
        loop = self.tag_loop.get(tag)
        if not loop:
            return None, None, None
        lid, kind = loop
        try:
            d = "up" if float(new) > float(old) else ("down" if float(new) < float(old) else None)
        except (TypeError, ValueError):
            d = None
        for r in self.rules:
            if r["loop_kind"] != kind:
                continue
            if r["direction"] != "any" and r["direction"] != d:
                continue
            if "in_block" in r and block not in r["in_block"]:
                continue
            return lid, kind, r["symbol"]
        return lid, kind, None


class SFCRunner:
    def __init__(self, engine: Engine, online: bool = False):
        self.e = engine
        self.online = online             # 在线：带 permit 的步还须人工“进入主流程”确认（§9.2）
        self.o = engine.o
        self.seq = self.o.sfc_sequence()
        self.mapper = SymbolMapper(self.o, engine.fid)
        self.round_cfg = self.o.meta.get("round", {})
        self.idx = -1
        self.cur: Seg | None = None
        self.round: Seg | None = None
        self.round_no = 0
        self.segments: list[Seg] = []
        self.ops: list[OpEvent] = []
        self.events: list[dict] = []
        self.finished = False
        self.aborted = False
        self._fallback_since: float | None = None

    # -------------------------------------------------------------- helpers
    def obj(self, i: int | None = None):
        return self.o[self.seq[self.idx if i is None else i]]

    @property
    def code(self) -> str | None:
        return self.obj().attrs["code"] if 0 <= self.idx < len(self.seq) else None

    @property
    def is_loop(self) -> bool:
        return 0 <= self.idx < len(self.seq) and self.obj().type == "LoopBlock"

    def _res(self, cid: str) -> Held:
        return self.e.results.get(cid, Held(False, None))

    def _enter(self, idx: int, t: float) -> None:
        self.idx = idx
        if idx >= len(self.seq):
            self.cur = None
            self.finished = True
            self.e.runtime["stage"] = None
            self.events.append({"t": t, "kind": "finished"})
            return
        ob = self.obj()
        self.cur = Seg("loop" if ob.type == "LoopBlock" else "step", ob.attrs["code"], t, instance_of=ob.id)
        self.segments.append(self.cur)
        self.round, self.round_no = None, 0
        self.e.runtime.update(stage=ob.attrs["code"], round_no=0, stage_start=t, next_leading=None)
        self.events.append({"t": t, "kind": "stage_change", "stage": ob.attrs["code"]})

    def _close_cur(self, end: float, note: str = "") -> None:
        self.cur.end = max(end, self.cur.start)
        if note:
            self.cur.note = note

    # ---------------------------------------------------------------- input
    def start(self, t: float) -> None:
        """批次开始（步序 1–12 开始）。"""
        self._enter(0, t)

    def confirm(self, cid: str, t: float) -> None:
        self.e.runtime["confirmed"][cid] = t
        self.events.append({"t": t, "kind": "confirm", "id": cid})

    def on_op(self, t: float, tag: str, old: Any, new: Any) -> OpEvent:
        block = self.code if self.is_loop else self._next_block_code()
        lid, kind, sym = self.mapper.map(tag, old, new, block)
        ev = OpEvent(t, tag, lid, kind, sym, self.code, None, "other" if lid is None else "step")
        self.ops.append(ev)
        if self.finished or self.cur is None or lid is None:
            return ev
        if self.is_loop:
            leading = sym in self.obj().attrs.get("leading", [])
            if self.round is not None:
                ev.round, ev.role = self.round.code, "in_round"
                self.round_last_op = t
            elif leading:
                steady_now = self._res("CRIT:steady").ok
                need = self.round_cfg.get("first_round_requires_steady", True) and self.round_no == 0
                if steady_now or not need:
                    self.round_no += 1
                    self.round = Seg("round", f"{self.code}#{self.round_no}", t, parent=self.code,
                                     instance_of=self.obj().id)
                    self.segments.append(self.round)
                    self.round_last_op = t
                    self.e.runtime["round_no"] = self.round_no
                    ev.round, ev.role = self.round.code, "leading"
                else:
                    ev.role = "pre_steady"
                    self.events.append({"t": t, "kind": "unsteady_op", "tag": tag, "symbol": sym})
            else:
                ev.role = "between"                       # 轮间微调
        else:
            nb = self._next_block_code()
            if nb and sym in self.o[f"SFC:{nb}"].attrs.get("leading", []) and self.e.runtime["next_leading"] is None:
                self.e.runtime["next_leading"] = t        # 供 done_inferred 使用
        return ev

    def _next_block_code(self) -> str | None:
        for i in range(self.idx + 1, len(self.seq)):
            ob = self.obj(i)
            if ob.type == "LoopBlock":
                return ob.attrs["code"]
            break
        return None

    # ----------------------------------------------------------------- tick
    def tick(self) -> None:
        if self.finished or self.cur is None:
            return
        t = self.e.t
        if self.idx > 0:
            ab = self._res("CRIT:abort")
            if ab.ok:
                end = ab.since if ab.since is not None else t
                if self.round:
                    self.round.end, self.round.note = max(end, self.round.start), "abort"
                self._close_cur(end, "abort")
                self.aborted = self.finished = True
                self.events.append({"t": end, "kind": "abort"})
                return
        for _ in range(len(self.seq)):                   # 同一秒内可连续推进多个步
            if not (self._step_loop() if self.is_loop else self._step_step()):
                break
            if self.finished:
                break

    def _step_step(self) -> bool:
        code = self.code
        done = self._res(f"CRIT:{code}:done")
        inferred = False
        if f"CRIT:{code}:done_manual" in self.o.objects or f"CRIT:{code}:done_inferred" in self.o.objects:
            done = self._res(f"CRIT:{code}:done_manual")
            if not done.ok:
                done = self._res(f"CRIT:{code}:done_inferred")
                inferred = done.ok
        if not done.ok:
            return False
        end = done.since if done.since is not None else self.e.t
        permit = self.obj().attrs.get("permit")
        if self.online and permit:
            tc = self.e.runtime["confirmed"].get(permit["confirm_id"])
            if tc is None:
                return False
            end = max(end, tc)
        self._close_cur(end, "系统推断，未人工确认" if inferred else "")
        if inferred:
            self.events.append({"t": end, "kind": "inferred", "stage": code})
        self._enter(self.idx + 1, self.cur.end)
        return True

    def _step_loop(self) -> bool:
        t = self.e.t
        steady = self._res("CRIT:steady")
        if self.round is not None:
            # 本轮动作打破了稳态 → 新的稳态起点即轮结束；动作小到没打破稳态（如分两步的小步）→
            # 末次动作后稳态又保持了所需时长，也算本轮结束（边界取末次动作时刻）
            need = self.round_cfg["quiet_s"] * self.e.time_scale
            quiet = steady.ok and t - getattr(self, "round_last_op", self.round.start) >= need
            if steady.ok and steady.since is not None and (steady.since > self.round.start or quiet):
                self.round.end = steady.since if steady.since > self.round.start else self.round_last_op
                self.events.append({"t": steady.since, "kind": "round_end", "round": self.round.code})
                self.round = None
            else:
                return self._check_fallback(t)
        if self._check_fallback(t):
            return True
        ex = self._res(f"CRIT:{self.code}:exit")
        if ex.ok:
            end = ex.since if ex.since is not None else t
            last = max((s.end for s in self.segments if s.kind == "round" and s.parent == self.code and s.end),
                       default=self.cur.start)
            self._close_cur(max(end, last))
            self._enter(self.idx + 1, self.cur.end)
            return True
        return False

    def _check_fallback(self, t: float) -> bool:
        """负荷回退（概要设计 v0.3 表 3-6）：负荷低于本块下限持续 fallback_load_s → 回退到负荷所在的循环块。
        返回 True 表示已切换位置。"""
        rng = self.obj().attrs.get("range") or {}
        lo = rng.get("load_min", 0)
        if lo <= 0:
            return False
        load = self.e.cur.get(f"DER:load_pct@{self.e.fid}")
        if load is None or not load < lo - 1:
            self._fallback_since = None
            return False
        self._fallback_since = self._fallback_since or t
        if t - self._fallback_since < self.round_cfg.get("fallback_load_s", 60) * self.e.time_scale:
            return False
        self._fallback_since = None
        target = None
        if self.round_cfg.get("fallback_move"):
            for i in range(self.idx - 1, -1, -1):
                ob = self.obj(i)
                r = ob.attrs.get("range") or {}
                if ob.type == "LoopBlock" and r.get("load_min", 0) - 1 <= load < r.get("load_max", 100):
                    target = i
                    break
        frm = self.code
        self.events.append({"t": t, "kind": "fallback", "from": frm, "load": round(float(load), 1),
                            "to": self.obj(target).attrs["code"] if target is not None else None})
        if target is None:
            return False
        if self.round:
            self.round.end, self.round.note = t, "负荷回退"
            self.round = None
        self._close_cur(t, f"负荷回退 → {self.obj(target).attrs['code']}")
        self._enter(target, t)
        self.cur.note = f"由 {frm} 负荷回退"
        code = self.code                       # 轮号接着该块已有的轮往下编（A#1…A#5 之后为 A#6）
        self.round_no = sum(1 for s in self.segments if s.kind == "round" and s.parent == code)
        self.e.runtime["round_no"] = self.round_no
        return True
