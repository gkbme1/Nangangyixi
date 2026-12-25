"""Load config/ontology/*.yaml into an Ontology (开发说明 §6.2, §6.5).

* the GasFurnace template is instantiated per furnace (F-001 from pfx "01");
* every role tag becomes a Signal object (`measures` its device);
* criteria / constraints / derived quantities are parsed and their `uses`
  relations are derived from the expressions; unknown references fail loading.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml

from .. import paths
from .model import Obj, Ontology
from .refs import NAV_BASES, NAV_HOPS, references

ONTO_DIR = paths.ontology_dir()

# 表达式中可用的函数（§7.1）；引擎在步骤 4 实现，这里只用于校验
FUNCTIONS = {"v", "limit", "slope", "std", "swing", "hold", "since", "vote", "count_beyond", "both", "sum", "min", "max", "all",
             "any", "abs", "stage", "round_no", "stage_elapsed", "predict", "rel", "others", "confirmed",
             "next_leading_detected"}


def _y(p: Path) -> Any:
    with open(p, encoding="utf-8") as f:
        return yaml.safe_load(f)


def _fmt(t: Any, **kw) -> Any:
    return [_fmt(x, **kw) for x in t] if isinstance(t, list) else str(t).format(**kw)


class _Builder:
    def __init__(self, base: Path):
        self.base = base
        self.types = _y(base / "types.yaml")
        std = paths.resource_dir() / "ontology" / "types.yaml"          # 升级保留现场的本体文件：新增的对象类型取出厂定义
        if std.exists():
            f = _y(std)
            self.types = {**self.types, "types": {**f["types"], **self.types["types"]}}
        self.o = Ontology(self.types)
        self.tpl = {}
        for p in sorted((base / "templates").glob("*.yaml")):
            t = _y(p)
            self.tpl[t["template"]] = t
        self.inst = _y(base / "instances.yaml")
        self.units: dict[str, str] = {}
        self.derived: dict[str, dict] = {}
        self.params: dict[str, Any] = {}
        self.main_furnace: str | None = None
        self.all_furnaces: list[str] = []

    # ------------------------------------------------------------ equipment
    def signal(self, tag: str, role: str, device: str, redundancy: list[str] | None = None) -> None:
        if tag not in self.o.objects:
            self.o.add(Obj(tag, "Signal", tag, {"tag": tag, "role": role, "unit": self.units.get(role, ""),
                                                **({"redundancy": redundancy} if redundancy else {})}))
        self.o.rel(tag, "measures", device)

    def signals(self, roles: dict, device: str) -> None:
        for role, tags in roles.items():
            if isinstance(tags, list):
                for t in tags:
                    self.signal(t, role, device, tags)
            else:
                self.signal(tags, role, device)

    def furnace(self, spec: dict) -> str:
        t = self.tpl[spec["template"]]
        pfx = spec["pfx"]
        self.units.update(t.get("role_units", {}))
        f = t["furnace"]
        fid = _fmt(f["id"], pfx=pfx)
        froles = {k: _fmt(v, pfx=pfx) for k, v in {**f["roles"], **t["furnace_roles"]}.items()}
        refs = {k: _fmt(v, pfx=pfx) for k, v in f.get("ref_roles", {}).items()}
        self.o.add(Obj(fid, "Furnace", f"裂解炉 {fid}", {"pfx": pfx, "template": spec["template"],
                                                          "design_feed": f["design_feed"], "roles": {**froles, **refs},
                                                          "ref_roles": sorted(refs)}))
        self.signals(froles, fid)
        for h, hs in f["hearths"].items():
            hid = f"{fid}/{h}"
            roles = {k: _fmt(v, pfx=pfx, h=h) for k, v in t["hearth_roles"].items()}
            roles.update({k: _fmt(hs[k], pfx=pfx) for k in ("damper", "feed_p")})
            self.o.add(Obj(hid, "Hearth", f"{fid} 炉膛{h}", {"hearth": h, "downstream": hs["downstream"],
                                                              "coils": hs["coils"], "roles": roles}))
            self.o.rel(fid, "contains", hid)
            self.signals(roles, hid)
            for c in hs["coils"]:
                cid = f"{fid}/C{c}"
                croles = {k: _fmt(v, pfx=pfx, c=c) for k, v in t["coil_roles"].items()}
                self.o.add(Obj(cid, "Coil", f"{fid} 炉管组{c}", {"coil": c, "roles": croles}))
                self.o.rel(hid, "contains", cid)
                self.signals(croles, cid)
            for n in range(1, t["burners"]["per_hearth"] + 1):
                bid = f"{hid}/BN{n:02d}"
                self.o.add(Obj(bid, "Burner", f"二级喷枪 {h}{n:02d}", {"no": n, "ignition_order": n}))
                self.o.rel(hid, "contains", bid)
        # 回路与阀门
        for lp in t["loops"]:
            for scope, kw, dev, roles in self._scopes(fid, lp["per"], pfx):
                lid = _fmt(lp["id"], **kw)
                attrs = {"tag": lid, "kind": lp["kind"]}
                self.o.add(Obj(lid, "ControlLoop", lid, attrs))
                self.o.rel(lid, "controls", dev)
                for part in ("pv", "sp", "op", "mode"):
                    if part in lp:
                        tags = roles[lp[part]]
                        attrs[part] = tags
                        for tg in tags if isinstance(tags, list) else [tags]:
                            self.o.rel(lid, "has_signal", tg)
        for va in t["valves"]:
            for scope, kw, dev, roles in self._scopes(fid, va["per"], pfx):
                tag = _fmt(va["id"], **kw)
                vid = f"V-{tag}"
                self.o.add(Obj(vid, "Valve", va["name"] + f" {tag}", {"tag": tag, "feedback": roles[va["role"]]}))
                self.o.rel(vid, "has_signal", roles[va["role"]])
                self.o.rel(vid, "controls", dev)
        return fid

    def _scopes(self, fid: str, per: str, pfx: str):
        o = self.o
        if per == "furnace":
            yield "furnace", {"pfx": pfx}, fid, o[fid].attrs["roles"]
        for hid in o.hearths(fid):
            h = o[hid].attrs["hearth"]
            if per == "hearth":
                yield "hearth", {"pfx": pfx, "h": h}, hid, o[hid].attrs["roles"]
            elif per == "coil":
                for cid in o.coils(hid):
                    yield "coil", {"pfx": pfx, "c": o[cid].attrs["coil"]}, cid, o[cid].attrs["roles"]

    def equipment(self) -> None:
        for spec in self.inst["furnaces"]:
            fid = self.furnace(spec)
            self.main_furnace = self.main_furnace or fid
            self.all_furnaces.append(fid)
        for a in self.inst.get("affected_furnaces", []):
            self.o.add(Obj(a["id"], "Furnace", f"裂解炉 {a['id']}（受影响对象）", {"affected": True, "roles": a["roles"]}))
            self.signals(a["roles"], a["id"])
        for s in self.inst.get("shared", []):
            self.o.add(Obj(s["id"], "SharedSystem", s["name"], {"roles": s["roles"]}))
            self.units.setdefault("pressure", "MPa")
            self.signals(s["roles"], s["id"])
            for f in s.get("supplies", []):
                self.o.rel(s["id"], "supplies", f)

    # ------------------------------------------------------------ knowledge
    def knowledge(self) -> None:
        proc = self.base / "process"
        for s in _y(proc / "sources.yaml")["sources"]:
            self.o.add(Obj(s["id"], "Source", s["ref"], {k: v for k, v in s.items() if k != "id"}))
        sfc = _y(proc / "sfc.yaml")
        for k, p in sfc.get("params", {}).items():
            self.params[k] = p
            self.o.add(Obj(f"PARAM:{k}", "Param", k, p))
        self.derived = self.inst.get("derived", {})
        for k, d in self.derived.items():
            self.o.add(Obj(f"DER:{k}", "Derived", k, d))
        for k, d in self.derived.items():
            self.uses(f"DER:{k}", d["expr"])
        # SFC
        st = sfc["steady"]
        self.o.add(Obj("CRIT:steady", "Criterion", "稳态", {"expr": " ".join(st["expr"].split()), "purpose": "steady",
                                                           "note": st.get("note", "")}))
        self.uses("CRIT:steady", st["expr"])
        self.o.rel("CRIT:steady", "derived_from", st["source"])
        ab = sfc.get("abort")
        if ab:
            self.o.add(Obj("CRIT:abort", "Criterion", "中止", {"expr": ab["expr"], "purpose": "abort"}))
            self.uses("CRIT:abort", ab["expr"])
            self.o.rel("CRIT:abort", "derived_from", ab["source"])
        prev = None
        for s in sfc["steps"]:
            sid = f"SFC:{s['id']}"
            is_loop = s.get("type") == "loop"
            attrs = {"code": s["id"], "name": s["name"], "actor": s.get("actor", "board")}
            for k in ("leading", "range", "std_min", "confirm", "permit", "post_check"):
                if k in s:
                    attrs[k] = s[k]
            self.o.add(Obj(sid, "LoopBlock" if is_loop else "Step", f"{s['id']} {s['name']}", attrs))
            for purpose in ("done", "exit", "gate", "done_manual", "done_inferred"):
                if purpose in s:
                    cid = f"CRIT:{s['id']}:{purpose}"
                    self.o.add(Obj(cid, "Criterion", f"{s['id']} {purpose}", {"expr": s[purpose], "purpose": purpose}))
                    self.o.rel(sid, "has_criterion", cid)
                    self.uses(cid, s[purpose])
            if "source" in s:
                self.o.rel(sid, "derived_from", s["source"])
            if prev:
                self.o.rel(prev, "next", sid)
            prev = sid
        self.symbols = sfc.get("symbols", [])
        self.round_def = sfc.get("round", {})
        # 约束与联锁
        cons = _y(proc / "constraints.yaml")
        fid = self.main_furnace
        for i in cons["interlocks"]:
            self.o.add(Obj(i["id"], "Interlock", i["name"], {"action": i["action"], "protects": i["protects"]}))
            p = i["protects"]
            targets = (self.all_furnaces if p == "furnace" else
                       self.o.out(p[len("others("):-1], "supplies") if p.startswith("others(") else [p])
            for f in targets:
                self.o.rel(i["id"], "protects", f)
            self.o.rel(i["id"], "derived_from", i["source"])
        for c in cons["constraints"]:
            attrs = {k: v for k, v in c.items() if k not in ("id", "name", "source", "applies_to")}
            self.o.add(Obj(c["id"], "Constraint", c["name"], attrs))
            for f in self.all_furnaces:                       # 每台炉都可能被导航
                for tag in self.resolve(c["input"].split("."), c.get("for_each"), f):
                    self.o.rel(c["id"], "input", tag)
            if "consequence_expr" in c:
                self.uses(c["id"], c["consequence_expr"])
            if "interlock" in c:
                self.o.rel(c["id"], "implements", c["interlock"])
            for a in c.get("applies_to", []):
                self.o.rel(c["id"], "bound_to", f"SFC:{a}")
            self.o.rel(c["id"], "derived_from", c["source"])
        # 规则
        for r in _y(proc / "rules.yaml")["rules"]:
            attrs = {k: v for k, v in r.items() if k not in ("id", "bind_to", "acts_on", "source")}
            attrs["acts_on_kinds"] = r.get("acts_on", [])
            self.o.add(Obj(r["id"], "Rule", r["id"], attrs))
            self.o.rel(r["id"], "bound_to", f"SFC:{r['bind_to']}")
            if r.get("applies_when"):
                self.uses(r["id"], r["applies_when"])
            for kind in r.get("acts_on", []):
                for f in self.all_furnaces:
                    loops = self.o.loops_of_kind(f, kind)
                    if not loops:
                        raise ValueError(f"{r['id']} acts_on 类型 {kind} 在 {f} 找不到回路")
                    for lp in loops:
                        self.o.rel(r["id"], "acts_on", lp)
            for src in r.get("source", []):
                self.o.rel(r["id"], "derived_from", src)

    # -------------------------------------------------- expression → uses
    def resolve(self, chain: list[str], for_each: str | None = None, furnace: str | None = None) -> list[str]:
        """导航路径 → 信号 / 派生量 对象 id。"""
        o, fid = self.o, furnace or self.main_furnace
        base, *path = chain
        if base == "k":
            if not for_each or not for_each.startswith("others("):
                raise ValueError(f"k.* 只能用于 for_each: others(...)：{chain}")
            shared = for_each[len("others("):-1]
            scope = o.others(shared, fid)
        elif base == "h":
            scope = o.hearths(fid)
        elif base == "c":
            scope = [c for h in o.hearths(fid) for c in o.coils(h)]
        elif base == "furnace":
            scope = [fid]
        elif base in o.objects and o[base].type == "SharedSystem":
            scope = [base]
        else:
            raise ValueError(f"无法解析的导航起点 {'.'.join(chain)}")
        if not path:
            return []
        *hops, role = path
        for hop in hops:
            if hop == "hearths":
                scope = [h for f in scope for h in o.hearths(f)]
            elif hop == "coils":
                scope = [c for h in scope for c in o.coils(h)]
            else:
                raise ValueError(f"未知导航 {hop}（{'.'.join(chain)}）")
        if role in self.derived:
            return [f"DER:{role}"]
        if role in ("design_feed",):
            return []
        out = []
        for s in scope:
            tags = o.role(s, role)
            out.extend(tags if isinstance(tags, list) else [tags])
        return out

    def uses(self, oid: str, expr: str) -> None:
        chains, names, calls = references(expr)
        unknown_calls = calls - FUNCTIONS
        if unknown_calls:
            raise ValueError(f"{oid}: 表达式使用了未定义的函数 {unknown_calls}")
        for ch in chains:
            if ch[0] in ("self", "proposed"):
                continue
            for target in self.resolve(ch):
                self.o.rel(oid, "uses", target)
        for n in names - NAV_BASES - {"True", "False", "None"}:
            if n in self.derived:
                self.o.rel(oid, "uses", f"DER:{n}")
            elif n in self.params:
                self.o.rel(oid, "uses", f"PARAM:{n}")
            elif n == "steady":
                self.o.rel(oid, "uses", "CRIT:steady")
            elif n in self.o.objects and self.o[n].type == "SharedSystem":
                pass
            else:
                raise ValueError(f"{oid}: 表达式引用了未定义的名字 {n!r}")


def load_definitions(base: str | Path | None = None) -> Ontology:
    b = _Builder(Path(base) if base else ONTO_DIR)
    b.equipment()
    b.knowledge()
    onto = b.o
    roles = {r for o in onto.objects.values() for r in (o.attrs.get("roles") or {})}
    clash = sorted(set(b.derived) & roles)
    if clash:                       # 派生量与信号角色同名时，x.role 会解析成派生量（曾导致 FuelGas.hv 被遮住）
        raise ValueError(f"派生量与信号角色同名：{clash}")
    onto.meta = {"main_furnace": b.main_furnace, "symbols": b.symbols, "round": b.round_def}
    return onto
