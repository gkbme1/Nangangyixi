"""Step 3: lightweight ontology (开发说明 §6, §12 中与本体相关的验收项)."""
import json
import re
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from backend.api import main as api_main
from backend.ontology.loader import load_definitions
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
