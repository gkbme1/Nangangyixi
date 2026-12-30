"""阶段综合分析：四份底稿由程序统计，AI 诊断可选、只收底稿、结果经程序核对、不改经验。"""
import copy
import json
import re

import pytest

from backend.engine import specific
from backend.engine.expr import Engine
from backend.offline import experience as X
from backend.offline import llm
from backend.offline import stage as ST
from test_differ import lib  # noqa: F401


@pytest.fixture(scope="module")
def made(lib):  # noqa: F811
    con, onto, rs = lib
    items = X.list_items(con)
    return con, onto, rs, items, {b: ST.brief(con, onto, items, rs, b) for b in "AD"}


def test_disjoint_only_when_provable(lib):  # noqa: F811
    e = Engine(lib[1])
    no = lambda a, b: specific.disjoint(a, b, e) and specific.disjoint(b, a, e)
    assert no("hv_level == '低'", "hv_level == '正常'") and no("load_pct < 70", "70 <= load_pct < 90")
    assert no("hv_level == '低' or hv_level == '高'", "hv_level == '正常' and load_pct < 70")
    assert not no("load_pct <= 70", "70 <= load_pct < 90")
    assert not no("hv_level == '低' or hv_level == '正常'", "hv_level == '正常'")
    assert not no("furnace.o2 < 2", "load_pct < 70")
    assert not specific.disjoint(None, "load_pct < 70", e)


def test_overlaps(made):
    con, onto, rs, items, b = made
    o = b["A"]["overlaps"]
    row = next(r for r in o["rows"] if set(r["items"]) == {"EXP-A-N-1", "EXP-A-P-2"})
    assert row["kind"] == "order" and row["rounds"] > 0 and not re.search(r"EXP|B-20", row["text"])
    assert all(set(p) != set(r["items"]) for p in o["apart"] for r in o["rows"])
    m = next(r for r in o["rows"] if set(r["items"]) == {"EXP-A-N-1", "EXP-A-P-1"})
    assert m["kind"] == "merge" and m["rounds"] == 0 and m["shared"] > 0                  # 样本不足的一档借用了全部热值的证据
    a = next(i for i in items if i["id"] == "EXP-A-N-1")
    twin, far, dead = copy.deepcopy(a), copy.deepcopy(a), copy.deepcopy(a)
    twin["id"], far["id"], dead["id"], dead["status"] = "T1", "T2", "T3", "rejected"
    far["attrs"]["params"]["feed_step"]["median"] *= 3
    ref = [r for r in rs if r["block"] == "A" and r["usage"] == "reference"]
    got = {tuple(sorted(r["items"])): r["kind"] for r in ST.overlaps(onto, ST.of_stage([a, twin, far, dead], "A"), ref)["rows"]}
    assert got == {("EXP-A-N-1", "T1"): "same", ("EXP-A-N-1", "T2"): "amount", ("T1", "T2"): "amount"}


def test_batches_and_factors(made):
    con, onto, rs, items, b = made
    rows = b["A"]["batches"]
    use = {r["batch"]: r["usage"] for r in rs if r["block"] == "A"}
    assert {r["id"] for r in rows} == {k for k, v in use.items() if v in ("reference", "abnormal")}
    trip = {r["batch"] for r in rs if r["result"] == "trip"}
    assert {r["id"] for r in rows if r["trip"]} == trip and all(r["problem"] for r in rows if r["trip"])
    assert not any(r["trip"] for r in b["D"]["batches"])                                 # 停车只算在发生的阶段
    assert not any(r["items"] for r in rows if r["usage"] == "abnormal")                 # 做法不从异常批次来
    f = {x["kind"]: x for x in b["A"]["factors"]}
    ab = {r["id"] for r in rows if r["usage"] == "abnormal"}
    assert not ab & {i for k in ("order", "amount") if k in f for g in f[k]["groups"] for i in g["batches"]}   # 做法归因只用参考批次
    assert set(f["outcome"]["groups"][1]["batches"]) == {r["id"] for r in rows if r["problem"]}
    for x in f.values():
        for r in x["rows"]:
            assert r["flag"] in ("stable", "maybe", "chance", "weak", "few")
            assert r["flag"] not in ("stable", "maybe") or r["chance"] <= .2


def test_gaps_and_blocks(made):
    con, onto, rs, items, b = made
    g = b["A"]["gaps"]
    assert "火焰状态" in g["unrecorded"] and g["questions"]
    assert any(v["short"] for d in g["dims"] for v in d["values"])
    assert ST.brief(con, onto, items, rs, "A") == b["A"]                                 # 同样数据同样结果
    with pytest.raises(ValueError):
        ST.brief(con, onto, items, rs, "17")


SECRET = "张三说先看火"


def test_payload_is_anonymous(made):
    con, onto, rs, items, b = made
    its = copy.deepcopy(items)
    for i in its:
        i["attrs"].update(text=SECRET, message=SECRET, answers={"x": {"text": SECRET}}, reason=SECRET)
    for i in its:
        if i["id"] == "RISK-A-001":
            i["attrs"]["trigger"] = "count_beyond(furnace.o2, 1) > 2 and '" + SECRET + "' != ''"
    p = json.dumps(ST.payload(b["A"], its), ensure_ascii=False)
    assert SECRET not in p and "手写条件" in p
    tags = {t for o in onto.objects.values() for t in [o.attrs.get("tag")] if t} if hasattr(onto, "objects") else set()
    assert not any(x["id"] in p for x in b["A"]["batches"] + b["A"]["items"]) and not any(t in p for t in tags)
    assert not re.search(r"B-20\d\d|EXP-|RISK-|DYN-|[A-Z]{2,4}-?\d{4}|furnace\.", p)


def test_diagnose_opt_in_checked_and_read_only(made, monkeypatch):
    con, onto, rs, items, b = made
    a, sent = copy.deepcopy(b["A"]), []
    a["overlaps"]["rows"] = [r for r in a["overlaps"]["rows"] if r["kind"] != "merge"]
    a["overlaps"]["apart"] = [["EXP-A-N-1", "EXP-A-P-1"]]
    ei, bi = ST._alias(a)
    weak = next(r["label"] for f in a["factors"] for r in f["rows"] if r["flag"] == "weak" and not any(q["label"] == r["label"] and q["flag"] in ("stable", "maybe") for g in a["factors"] for q in g["rows"]))
    ans = {"overall": f"{bi[a['batches'][0]['id']]}与经验 1 相近，建议 987.6", "overlaps": [
        {"items": [ei["EXP-A-N-1"], ei["EXP-A-P-2"]], "advice": "split", "keep": "", "reason": "顺序相反"},
        {"items": [ei["EXP-A-N-1"], ei["EXP-A-P-1"]], "advice": "merge", "reason": "x"},
        {"items": [ei["EXP-A-N-1"], "经验99"], "advice": "keep", "reason": "x"}, {"items": [1, 2], "advice": "keep"}, "bad"],
        "causes": [{"type": "condition", "vars": [weak], "text": "漏了条件"}, {"type": "habit", "vars": None, "text": "班组习惯"}, {"type": "x", "text": "y"}],
        "levels": [{"item": ei["EXP-A-N-1"], "level": "推荐", "reason": "r"}, {"item": ei["RISK-A-001"], "level": "推荐", "reason": "r"}, {"item": ei["EXP-A-P-2"], "level": "发布"}],
        "checks": ["当时火焰如何？", 5]}
    conf = {"enabled": True, "share_stats": True, "share_stage": False, "model": "m", "timeout_s": 60}
    monkeypatch.setattr(llm, "config", lambda: conf)
    monkeypatch.setattr(llm, "chat", lambda s, u, c=None: (sent.append(u), json.dumps(ans))[1])
    with pytest.raises(ValueError):
        ST.diagnose(a, items)
    assert not sent and llm.DEFAULTS["share_stage"] is False
    conf["share_stage"] = True
    before = json.dumps(X.list_items(con), ensure_ascii=False, sort_keys=True, default=str)
    r = ST.diagnose(a, items)
    assert a["batches"][0]["id"] in r["overall"] and a["items"][0]["id"] in r["overall"] and r["unknown"] == ["987.6"]
    assert [o["items"] for o in r["overlaps"]] == [["EXP-A-N-1", "EXP-A-P-2"], ["EXP-A-N-1", "EXP-A-P-1"]]
    assert r["overlaps"][0]["warn"] is None and "不会同时成立" in r["overlaps"][1]["warn"]
    assert "不支持" in r["causes"][0]["warn"] and r["causes"][1]["warn"] is None and len(r["causes"]) == 2
    assert [x["item"] for x in r["levels"]] == ["EXP-A-N-1"] and r["checks"] == ["当时火焰如何？"] and r["dropped"] == 6
    assert json.dumps(X.list_items(con), ensure_ascii=False, sort_keys=True, default=str) == before
    for bad in ("{}", '{"overall": 3}'):
        monkeypatch.setattr(llm, "chat", lambda *_, bad=bad: bad)
        with pytest.raises(ValueError):
            ST.diagnose(a, items)
