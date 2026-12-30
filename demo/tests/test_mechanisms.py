"""“策略与机制”接口：数值取自当前本体版本与生效配置，只读，不出现写死的阈值。"""
import copy
import re
from pathlib import Path

import pytest
import yaml
from fastapi.testclient import TestClient

from backend.api import main as api_main
from backend.api import mechanisms as M
from backend.engine import advice
from backend.offline import data as D
from backend.offline import scope as OS
from backend.ontology import versions as V
from backend.ontology.explain import Explainer
from backend.ontology.loader import load_definitions
from backend.predictor.fopdt import online_config
from backend.store import db as store

ROOT = Path(__file__).resolve().parents[1]
URL = "/api/meta/mechanisms"


@pytest.fixture
def env(tmp_path, monkeypatch):
    p = tmp_path / "demo.db"
    con = store.connect(p)
    V.publish(con, note="t")
    monkeypatch.setattr(api_main, "DB_PATH", p)
    api_main._onto.cache_clear()
    yield TestClient(api_main.app), con
    con.close()
    api_main._onto.cache_clear()


def rows(d):
    return {(t["id"], r["path"]): r for t in d["tables"] for r in t["rows"]}


def test_values_come_from_live_config_and_every_path_exists(env):
    d = env[0].get(URL).json()
    onto = load_definitions()
    src = {"offline.yaml": D.offline_config(), "online.yaml": online_config(), "variables.yaml": OS.cfg(), "ontology/process/sfc.yaml": onto.meta["round"]}
    for t in d["tables"]:
        for r in t["rows"]:
            v = src[t["file"]]
            for k in r["path"].split("."):
                v = v[k]
            assert r["value"] == v and r["text"] not in ("", "未配置"), r
    assert d["version"] == "v1" and len(rows(d)) == sum(len(t["rows"]) for t in d["tables"]) > 50


def test_changed_config_shows_up(env, monkeypatch):
    c = copy.deepcopy(D.offline_config())
    c["extract"]["min_batches"] = 7
    c["evidence"]["credibility"]["高"] = {"batches": 9, "rounds": 33}
    del c["review"]["cot_low_flag"]                              # 现场旧配置缺项：如实显示，不报错
    monkeypatch.setattr(D, "offline_config", lambda: c)
    r = rows(env[0].get(URL).json())
    assert r["extract", "extract.min_batches"]["text"] == "7 批" and r["credibility", "evidence.credibility.高"]["text"] == "至少 9 批且 33 轮"
    assert r["review", "review.cot_low_flag"]["text"] == "未配置"


def test_ontology_part_follows_published_version(env):
    """改了定义文件但没发布时显示旧值；发布后显示新值。"""
    c, con = env
    d = c.get(URL).json()
    assert [s["code"] for s in d["segmentation"]["steps"]] == ["PREP", "13", "A", "17", "18", "B", "19", "C", "D", "21"]
    a = d["segmentation"]["steps"][2]
    assert a["loop"] and a["leading"] == ["提量", "燃料跟进"] and a["criteria"][0]["text"] == "达到稳态；负荷不低于 69.5%"
    o = load_definitions()
    o["CRIT:A:exit"].attrs["expr"] = "steady and load_pct >= 65"
    o["CRIT:steady"].attrs["expr"] = o["CRIT:steady"].attrs["expr"].replace(", 90))", ", 45))")
    o["RULE-A"].attrs["text"] = "新规则"
    o.meta["round"]["quiet_s"] = 77
    V.publish(con, o)
    d = c.get(URL).json()
    assert d["version"] == "v2" and d["segmentation"]["steps"][2]["criteria"][0]["text"].endswith("65%")
    assert "连续保持 45 秒" in d["segmentation"]["steady"]["head"] and rows(d)["round", "quiet_s"]["text"] == "77 秒"
    assert next(r for r in d["rules"] if r["id"] == "RULE-A")["text"] == "新规则"
    assert "45 秒" in next(x for x in d["assumed"] if x["what"] == "稳态判据")["text"]


def test_rules_constraints_and_assumed(env):
    d = env[0].get(URL).json()
    o = load_definitions()
    assert {r["id"] for r in d["rules"]} == {r.id for r in o.by_type("Rule")}
    c = d["constraints"]
    assert c["total"] == len(o.by_type("Constraint")) == c["interlock"] + c["cross"] + c["procedure"]
    assert next(i for i in c["items"] if i["id"] == "LIMIT-04")["yellow"] == 26.75                  # 百分比余量已换算
    marks = {x["mark"] for x in d["assumed"]}
    assert marks == {"assumed", "calibrate"} and any("热值" in x["what"] for x in d["assumed"])
    assert not any("合并窗口" in x["what"] for x in d["assumed"])                                     # 没有用到的不列入待标定


def test_unused_mark_is_true():
    """标为“未使用”的，代码里确实没有读取；其他项都能在代码里找到。"""
    code = "".join(p.read_text(encoding="utf-8") for p in (ROOT / "backend").rglob("*.py") if p.name != "mechanisms.py")
    for t in M.labels()["tables"]:
        for r in t["rows"]:
            k = next((k for k in reversed(r["path"].split(".")) if re.fullmatch(r"[a-z_0-9]+", k) and k not in ("hv", "hv_value", "load_pct", "cot_avg", "feed_pv", "fg_p", "feed_p")))
            assert bool(re.search(rf"[\"']{k}[\"']", code)) is not bool(r.get("unused")), r["path"]


def test_label_file_has_no_threshold_values():
    """说明文字里不抄数值：模板里除 {…} 外只允许解释刻度用的 0.5、1。"""
    for t in yaml.safe_load((ROOT / "config" / "mechanisms.yaml").read_text(encoding="utf-8"))["tables"]:
        for r in t["rows"]:
            assert set(re.findall(r"\d+(?:\.\d+)?", re.sub(r"\{.*?\}", "", r.get("text", "")))) <= {"0.5", "1"}, r


def test_explainer_covers_all_criteria_and_never_guesses():
    o = load_definitions()
    e = Explainer(o, D.ui_config(), D.offline_config()["situation"]["quantities"])
    for c in o.by_type("Criterion"):
        t = e.text(c.attrs["expr"])
        assert t and not re.search(r"[a-z]+_[a-z]+|\bh\.|furnace|hold|slope", t), (c.id, t)
    for bad in ("count_beyond(h.fg_p, 1) > 2", "load_pct >", "v(furnace.unknown) > 1", "1 < load_pct < 5", "load_pct", None):
        assert e.text(bad) is None


def test_ai_is_used_in_three_places_only():
    """页面写明“不依赖大模型，AI 只用在三处”：解析改过的总结文字（distill.review）、解读做法差异（differ.explain）、阶段综合诊断（stage.diagnose）。"""
    calls = {}
    for p in (ROOT / "backend").rglob("*.py"):
        if p.name != "llm.py" and (n := len(re.findall(r"\b(?:llm|LLM)\.(?:chat|parse_json)\(", p.read_text(encoding="utf-8")))):
            calls[p.name] = n
    assert calls == {"distill.py": 2, "differ.py": 2, "stage.py": 2, "offline.py": 1}                                # offline.py 的一处是设置页“测试连接”
    assert 'LLM.chat("你是连接测试。"' in (ROOT / "backend" / "api" / "offline.py").read_text(encoding="utf-8")
    import inspect
    from backend.offline import differ, distill, stage
    assert "llm.chat(" in inspect.getsource(stage.diagnose) and inspect.getsource(stage).count("llm.chat(") == 1
    assert "llm.chat(" in inspect.getsource(differ.explain) and inspect.getsource(differ).count("llm.chat(") == 1
    assert "llm.chat(" in inspect.getsource(distill.review) and inspect.getsource(distill).count("llm.chat(") == 1


def test_rank_text_matches_engine_and_api_is_read_only(env):
    t = (ROOT / "frontend" / "src" / "components" / "RankRules.tsx").read_text(encoding="utf-8")
    names = {"practice": "做法一致", "level": "推荐级别", "specific": "条件更具体", "match": "匹配程度", "batches": "样本批次数"}
    want = [x for k in advice.RANK_BY if k != "id" for x in ([names[k], names["specific"]] if k == "level" else [names[k]])]
    assert re.findall(r"<li><b>(.+?)</b>", t) == want
    before = env[1].execute("SELECT COUNT(*) FROM onto_object").fetchone()[0]
    assert env[0].get(URL).json() == env[0].get(URL).json() and env[0].post(URL).status_code == 405
    assert env[1].execute("SELECT COUNT(*) FROM onto_object").fetchone()[0] == before
