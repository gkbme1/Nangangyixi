"""In-memory ontology object graph (开发说明 §6)."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable

import networkx as nx


@dataclass
class Obj:
    id: str
    type: str
    name: str = ""
    attrs: dict[str, Any] = field(default_factory=dict)
    status: str | None = None          # Experience / RiskPattern 状态

    def to_dict(self) -> dict:
        d = {"id": self.id, "type": self.type, "name": self.name, "attrs": self.attrs}
        if self.status:
            d["status"] = self.status
        return d


class Ontology:
    def __init__(self, types: dict | None = None, version: str | None = None):
        self.types = types or {}
        self.version = version
        self.objects: dict[str, Obj] = {}
        self.g = nx.MultiDiGraph()

    # ---------------------------------------------------------------- build
    def add(self, obj: Obj) -> Obj:
        if obj.id in self.objects:
            raise ValueError(f"本体对象重复：{obj.id}")
        if self.types and obj.type not in self.types["types"]:
            raise ValueError(f"未知对象类型 {obj.type}（{obj.id}）")
        self.objects[obj.id] = obj
        self.g.add_node(obj.id)
        return obj

    def rel(self, src: str, rel: str, dst: str) -> None:
        for x in (src, dst):
            if x not in self.objects:
                raise ValueError(f"关系 {src} -{rel}-> {dst}：对象 {x} 不存在")
        if self.types and rel not in self.types["relations"]:
            raise ValueError(f"未知关系 {rel}")
        if not any(d.get("rel") == rel for d in self.g.get_edge_data(src, dst, default={}).values()):
            self.g.add_edge(src, dst, rel=rel)

    # ---------------------------------------------------------------- query
    def __getitem__(self, oid: str) -> Obj:
        return self.objects[oid]

    def get(self, oid: str) -> Obj | None:
        return self.objects.get(oid)

    def relations(self) -> list[tuple[str, str, str]]:
        return sorted((u, d["rel"], v) for u, v, d in self.g.edges(data=True))

    def out(self, oid: str, rel: str | None = None, type: str | None = None) -> list[str]:
        r = [v for _, v, d in self.g.out_edges(oid, data=True) if rel is None or d["rel"] == rel]
        return sorted({x for x in r if type is None or self.objects[x].type == type})

    def inn(self, oid: str, rel: str | None = None, type: str | None = None) -> list[str]:
        r = [u for u, _, d in self.g.in_edges(oid, data=True) if rel is None or d["rel"] == rel]
        return sorted({x for x in r if type is None or self.objects[x].type == type})

    def by_type(self, *types: str) -> list[Obj]:
        return [o for o in self.objects.values() if o.type in types]

    def category(self, oid: str) -> str:
        return self.types["types"][self.objects[oid].type]["category"]

    # ---------------------------------------------------------- navigation
    def furnaces(self, include_affected: bool = False) -> list[Obj]:
        return [o for o in self.by_type("Furnace") if include_affected or not o.attrs.get("affected")]

    def hearths(self, furnace_id: str) -> list[str]:
        return self.out(furnace_id, "contains", "Hearth")

    def coils(self, hearth_id: str) -> list[str]:
        return self.out(hearth_id, "contains", "Coil")

    def role(self, oid: str, role: str) -> Any:
        """对象的信号角色 → 位号（或位号列表）。"""
        roles = self.objects[oid].attrs.get("roles", {})
        if role not in roles:
            raise KeyError(f"{oid} 没有信号角色 {role}")
        return roles[role]

    def others(self, shared_id: str, furnace_id: str) -> list[str]:
        """公用系统供给的、除当前炉以外的炉（跨炉影响，§7.1 others()）。"""
        return [f for f in self.out(shared_id, "supplies") if f != furnace_id]

    def loops_of_kind(self, furnace_id: str, kind: str) -> list[str]:
        scope = {furnace_id, *self.hearths(furnace_id)}
        scope |= {c for h in self.hearths(furnace_id) for c in self.coils(h)}
        return sorted(l.id for l in self.by_type("ControlLoop")
                      if l.attrs["kind"] == kind and set(self.out(l.id, "controls")) & scope)

    def signals_closure(self, ids: Iterable[str]) -> set[str]:
        """从判据/规则/派生量/回路出发，经 uses / acts_on / has_signal 收集最终的信号。"""
        seen, out, stack = set(), set(), list(ids)
        while stack:
            x = stack.pop()
            if x in seen:
                continue
            seen.add(x)
            t = self.objects[x].type
            if t == "Signal":
                out.add(x)
                continue
            for rel in ("uses", "acts_on", "has_signal", "input"):
                stack.extend(self.out(x, rel))
        return out

    def related(self, sfc_id: str, furnace: str | None = None) -> dict[str, list[str]]:
        """步 / 循环块 的相关回路与信号：由判据、绑定的规则 / 经验、绑定的约束自动推出（§7.3）。
        给出 furnace 时只保留该炉（及公用设备）的回路，例如批次日志只看该批次所在的炉。"""
        crit = self.out(sfc_id, "has_criterion")
        bound = self.inn(sfc_id, "bound_to")
        sig = self.signals_closure(crit + bound)
        loops = {l for b in bound for l in self.out(b, "acts_on", "ControlLoop")}
        loops |= {l for s in sig for l in self.inn(s, "has_signal", "ControlLoop")}
        if furnace:
            others = {f.id for f in self.furnaces()} - {furnace}
            on_other = lambda d: any(d == f or d.startswith(f + "/") for f in others)
            loops = {l for l in loops if not any(on_other(d) for d in self.out(l, "controls"))}
        return {"loops": sorted(loops), "signals": sorted(sig)}

    def used_by(self, signal_id: str) -> list[str]:
        """哪些判据、约束、规则、派生量用到了这个信号（含经回路、派生量间接用到）。"""
        direct = set(self.inn(signal_id, "uses")) | set(self.inn(signal_id, "input"))
        for loop in self.inn(signal_id, "has_signal", "ControlLoop"):
            direct |= set(self.inn(loop, "acts_on"))
        frontier = [d for d in direct if self.objects[d].type == "Derived"]
        while frontier:
            d = frontier.pop()
            for u in self.inn(d, "uses"):
                if u not in direct:
                    direct.add(u)
                    if self.objects[u].type == "Derived":
                        frontier.append(u)
        return sorted(direct)

    def sfc_sequence(self) -> list[str]:
        first = [o.id for o in self.by_type("Step", "LoopBlock") if not self.inn(o.id, "next")]
        seq, cur = [], first[0] if first else None
        while cur:
            seq.append(cur)
            nxt = self.out(cur, "next")
            cur = nxt[0] if nxt else None
        return seq
