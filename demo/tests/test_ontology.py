"""Step 3: lightweight ontology (开发说明 §6, §12 中与本体相关的验收项)."""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api import main as api_main
from backend.ontology.loader import load_definitions
from backend.ontology.describe import Describer
from backend.ontology import versions as V
from backend.sim.config import build_tagmap, load_sim_config
from backend.store import db as store

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture(scope="module")
def onto():
    return load_definitions()


def test_f001_instantiated_from_template(onto):
    f = onto["F-001"]
    assert f.attrs["template"] == "GasFurnace" and f.attrs["pfx"] == "01"
    assert onto.hearths("F-001") == ["F-001/A", "F-001/B"]
    assert len(onto.coils("F-001/A")) == 4 and len(onto.coils("F-001/B")) == 4
    assert onto["F-001/A"].attrs["roles"]["feed_sp"] == "FIC01000A.SP"
    assert len(onto.out("F-001/B", "contains", "Burner")) == 24


def test_ontology_signals_match_simulator_tags(onto):
    """本体与模拟器各自由模板生成位号，两边必须一致（两台炉都由模板展开 + 公用）。"""
    sim_tags = set(build_tagmap(load_sim_config()).all_tags()) | \
        set(build_tagmap(load_sim_config(overrides={"pfx": "02", "other_pfx": "01"})).all_tags())
    onto_tags = {o.id for o in onto.by_type("Signal")}
    assert sim_tags == onto_tags


def test_cross_furnace_from_supplies_relation(onto):
    assert onto.others("FeedHeader", "F-001") == ["F-002"]
    assert onto.others("FeedHeader", "F-002") == ["F-001"]
    ins = onto.out("CROSS-01", "input")                  # 每台炉都可能是“另一台”：两台炉的原料压力都是输入
    assert {"PZT02010A", "PZT02010B", "PZT02010C", "PZT01010A"} <= set(ins)
    assert set(onto.out("ILK-OTHER-FEED-LL", "protects")) == {"F-001", "F-002"}


def test_related_loops_inferred_from_relations(onto):
    a = onto.related("SFC:A")
    assert {l for l in a["loops"] if "01" in l[:6]} == {"FIC01000A", "FIC01000B", "QIC01081A", "QIC01081B", "HV01-A", "HV01-B"}
    assert {"FIC02000A", "QIC02081B", "HV02-A"} <= set(a["loops"])        # 规则作用于两台炉的同名回路
    assert set(onto.related("SFC:A", "F-001")["loops"]) == {"FIC01000A", "FIC01000B", "QIC01081A", "QIC01081B", "HV01-A", "HV01-B"}
    assert "TIC01000A.PV" in a["signals"]                 # 经 exit → steady 判据推出
    s17 = onto.related("SFC:17")
    assert "PIC00010.PV" in s17["signals"] and len([l for l in s17["loops"] if l.startswith("FIC0104")]) == 8
    assert "CRIT:17:done" in onto.used_by("PIC00010.PV")
    assert {"RULE-A", "DER:load_pct"} <= set(onto.used_by("FIC01000A.PV"))


def test_sfc_sequence(onto):
    assert [onto[s].attrs["code"] for s in onto.sfc_sequence()] == \
        ["PREP", "13", "A", "17", "18", "B", "19", "C", "D", "21"]


def test_unknown_reference_fails_loading(tmp_path):
    import shutil
    base = tmp_path / "ontology"
    shutil.copytree(ROOT / "config" / "ontology", base)
    p = base / "process" / "sfc.yaml"
    p.write_text(p.read_text(encoding="utf-8").replace("v(h.sec_p) > 40", "v(h.sec_pp) > 40"), encoding="utf-8")
    with pytest.raises(KeyError, match="sec_pp"):
        load_definitions(base)


def test_no_tags_hardcoded_in_backend_code():
    """代码中不写死位号（§2 关键约束）：位号只出现在 config/ 与测试里。"""
    pat = re.compile(r"[\"'](FIC|TIC|QIC|PZT|XZSO|HZSO|TZT|LZT|PIC|AI)\d{3,}")
    bad = [str(p) for p in (ROOT / "backend").rglob("*.py") if pat.search(p.read_text(encoding="utf-8"))]
    assert bad == []


@pytest.fixture()
def db(tmp_path):
    con = store.connect(tmp_path / "t.db")
    yield con
    con.close()


def test_publish_is_versioned_and_idempotent(db):
    v1, created = V.publish(db, note="init")
    assert (v1, created) == ("v1", True)
    assert V.publish(db) == ("v1", False)
    o = V.load_version(db, "v1")
    assert len(o.objects) == len(load_definitions().objects)
    assert o.related("SFC:A") == load_definitions().related("SFC:A")


def test_confirmed_experience_published_in_new_version(db):
    V.publish(db, note="init")
    exp = {"id": "EXP-A-001", "type": "Experience", "name": "EXP-A-001",
           "attrs": {"bind_to": "A", "acts_on": ["feed", "heat"], "text": "示例经验", "sources": ["SRC-PROC-5.1.3.8.2"]}}
    db.execute("INSERT INTO onto_object (id, version, type, data_json, status) VALUES (?,?,?,?,?)",
               ("EXP-A-001", V.WORKING, "Experience", json.dumps(exp, ensure_ascii=False), "draft"))
    db.commit()
    assert V.publish(db)[1] is False                     # 草稿不发布
    db.execute("UPDATE onto_object SET status='confirmed' WHERE id='EXP-A-001' AND version=?", (V.WORKING,))
    v2, created = V.publish(db, note="发布经验")
    assert (v2, created) == ("v2", True)
    o = V.load_version(db, v2)
    assert o["EXP-A-001"].status == "published"
    assert o.out("EXP-A-001", "bound_to") == ["SFC:A"]
    assert set(o.out("EXP-A-001", "acts_on")) == {"FIC01000A", "FIC01000B", "QIC01081A", "QIC01081B"}
    assert V.diff(db, "v1", v2)["added"] == ["EXP-A-001"]
    assert "EXP-A-001" not in V.load_version(db, "v1").objects   # 旧版本不受影响
    v3, created = V.publish(db)                           # 已发布经验随后续版本沿用
    assert not created and v3 == "v2"


def test_api(tmp_path, monkeypatch):
    dbp = tmp_path / "api.db"
    c = store.connect(dbp)
    V.publish(c, note="init")
    c.close()
    monkeypatch.setattr(api_main, "DB_PATH", dbp)
    api_main._onto.cache_clear()
    cl = TestClient(api_main.app)
    assert cl.get("/api/ontology/versions").json()["current"] == "v1"
    g = cl.get("/api/ontology/graph", params={"types": "Furnace,SharedSystem"}).json()
    assert {(e["source"], e["rel"], e["target"]) for e in g["edges"]} >= {("FeedHeader", "supplies", "F-002")}
    d = cl.get("/api/ontology/object/SFC:A").json()
    assert d["sfc"]["rules"][0]["id"] == "RULE-A" and d["sfc"]["related_loops"]
    assert cl.get("/api/ontology/object/PIC00010.PV").json()["used_by"][0]["id"] == "CRIT:17:done"
    assert cl.get("/api/ontology/object/NOPE").status_code == 404
    api_main._onto.cache_clear()


# ------------------------------------------------------------------ 本体浏览页用的中文说明
@pytest.fixture
def web(tmp_path, monkeypatch):
    dbp = tmp_path / "view.db"
    c = store.connect(dbp)
    V.publish(c, note="init")
    c.close()
    monkeypatch.setattr(api_main, "DB_PATH", dbp)
    api_main._onto.cache_clear()
    yield TestClient(api_main.app)
    api_main._onto.cache_clear()


def test_view_is_chinese(web):
    """每个对象都有中文说明：没有漏登记的属性，说明里没有 JSON 或表达式；原文另放。"""
    o = api_main.onto(None)
    code = re.compile(r"[{}\[\]]|\w\.\w+_|_\w+\(|\bNone\b|\bTrue\b")
    for x in o.objects.values():
        d = web.get(f"/api/ontology/object/{x.id}").json()
        v = d["view"]
        assert not v["other"], (x.id, v["other"])
        said = [v["label"], v["summary"] or "", *(f["label"] for f in v["facts"]), *(p["label"] + p["value"] for p in v["params"]), *(r["label"] for r in v["roles"])]
        said += [] if x.type in ("Signal", "ControlLoop", "Valve") else [f["value"] for f in v["facts"]]       # 这几类的值就是位号
        assert not [t for t in said if code.search(t)], (x.id, said)
        assert all(e["phrase"] and e["label"] for e in d["out"] + d["in"])
        if x.type == "Criterion":
            assert v["criterion"]["items"] and v["raw"][0]["text"] == x.attrs["expr"]


def test_view_values_follow_ontology(web):
    o = api_main.onto(None)
    d = web.get("/api/ontology/object/SFC:A").json()["sfc"]
    p = {x["key"]: x["value"] for x in d["rules"][0]["view"]["params"]}
    r = o["RULE-A"].attrs["params"]
    assert p == {"feed_step": f"{r['feed_step']:g} t/h", "fuel_delay_s": f"{r['fuel_delay_s']:g} s", "fuel_ratio": f"{r['fuel_ratio']:g} %/(t/h)", "wait_min": f"{r['wait_min']:g} min"}
    assert d["criteria"][0]["expr"] == o["CRIT:A:exit"].attrs["expr"] and "69.5%" in d["criteria"][0]["zh"]["text"]
    assert {c["id"] for c in d["always"]} | {c["id"] for c in d["constraints"]} == {c.id for c in o.by_type("Constraint")}
    rel = o.related("SFC:A")
    ch = d["chain"]
    assert (ch["n_loops"], ch["n_signals"]) == (len(rel["loops"]), len(rel["signals"]))
    assert {l["id"] for g in ch["loops"] for l in g["items"]} == set(rel["loops"]) and {s for g in ch["signals"] for s in g["items"]} == set(rel["signals"])
    c = next(x for x in d["always"] if x["id"] == "LIMIT-02")
    assert c["limit_text"] == f"≤ {o['LIMIT-02'].attrs['limit']} MPa" and c["action"] and c["sources"]
    cons = lambda i: {x["id"] for x in web.get(f"/api/ontology/object/{i}").json()["constraints"]}
    assert "LIMIT-02" in cons("F-001/A") and "LIMIT-02" in cons("F-001") and cons("FeedHeader") == {"CROSS-01"}
    # 算法说明与表达式对不上时只给原文
    x = o["DER:load_pct"]
    how = lambda: [f for f in Describer(o).view(x.id)["facts"] if f["label"] == "怎么算"]
    assert how()
    keep, x.attrs = x.attrs, {**x.attrs, "expr": "1 + 1"}
    try:
        assert not how()
    finally:
        x.attrs = keep


def test_topology(web):
    o = api_main.onto(None)
    t = web.get("/api/ontology/topology").json()
    assert {s["id"]: s["supplies"] for s in t["systems"]}["FeedHeader"] == ["F-001", "F-002"]
    assert [f["id"] for f in t["furnaces"] if f["main"]] == [o.meta["main_furnace"]]
    hs = [h for f in t["furnaces"] for h in f["hearths"]]
    n = lambda k: sum(len(h[k]) for h in hs)
    assert (len(t["furnaces"]), len(hs), n("coils"), n("burners"), n("valves")) == tuple(len(o.by_type(x)) for x in ("Furnace", "Hearth", "Coil", "Burner", "Valve"))
    loops = [i for x in [*t["furnaces"], *hs] for g in x["loops"] for i in g["items"]]
    assert sorted(loops) == sorted(l.id for l in o.by_type("ControlLoop"))
