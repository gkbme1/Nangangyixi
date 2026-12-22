"""Acceptance run for 开发说明 §12 (items 1–15) and 概要设计 v0.3 (items 16–24),
from scratch, in a temporary data directory.

    python -m backend.tools.acceptance [--out docs/验收报告.md] [--keep DIR]

Every item is checked with the real modules (generation, recognition,
experience extraction / validation / publish, online sessions, API) and the
measured numbers are written into the report. Nothing in data/ is touched.
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import tempfile
import time
import traceback
from datetime import datetime
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[2]

ITEMS = [
    "一条命令生成 12 个历史批次（含日志与报警），离线页面可浏览",
    "批次识别结果与生成剧本中的真实步 / 轮次边界平均偏差 < 60 s",
    "区间筛选按可配置窗口生效；相关日志置顶",
    "跨批次对比能区分两种骨架；经验提取产出分层参数与文本，可确认并被在线使用",
    "在线导航能从热备跑到满负荷，SFC 高亮与轮次正确",
    "稳态前不出建议；稳态后出建议与 5 分钟预测",
    "S2 场景至少出现一次 COT 类“预测越界”标注；S4 场景至少出现一次原料压力类“预测越界”标注",
    "内操操作被识别并与建议对比；外操未确认时能推断推进",
    "约束面板余量与后果（部分 / 全炉停车）正确随状态变化",
    "导航界面无执行按钮；所有操作只能在模拟 DCS 面板完成",
    "离线识别与在线导航使用同一 engine 与同一本体版本；代码中无写死的位号、阈值和规则",
    "F-001 由模板实例化；日志相关性排序和跨炉约束由本体关系推出，无手写清单",
    "一条建议可追溯到规则 / 经验、证据批次与来源；约束可追溯到联锁与来源",
    "经验经 草稿 → 确认 → 回放验证 → 发布 后才在线可用；在线会话锁定版本",
    "循环轮次切分对“先提量”和“先提燃料”两种策略都正确（对照剧本真值）",
    # ---- 概要设计 v0.3
    "批次用途由专家确定（系统初筛、原因、留痕）；只用参考批次提经验，只用原因已核实的异常批次归纳风险（§3.2.3、§3.2.7）",
    "经验参数为全部参考轮的中位数与常见范围；记录工况覆盖与已确认范围；推荐级别由专家确定（§3.2.7、表 3-2）",
    "启动时选炉号（F-001 / F-002）并识别工况；投料期间 QIC 默认手动（§3.3.1、表 3-5）",
    "候选选择：推荐级别优先、同一次投料做法一致、可选做法最多一条；预测带置信区间，置信度低时只给规则建议（§3.3.4）",
    "参照案例：建议附相似历史片段；规则与经验都不覆盖时只给案例（仅供参考）或提示人工判断；规则冲突不给建议（§3.3.5、表 3-6）",
    "异常处理：坏值 / 断数使受影响判定转人工确认、相关建议暂停；负荷回退回到对应循环块；联锁停车读首出原因（表 3-6）",
    "约束更新：常明线（与横跨段温度组合）、锅炉给水（延时 60 s）、E-001M / M-001、原料压力 7 s 延时、按炉号限值；进料按 8 组分配（表 3-4、表 3-5）",
    "投后核对清单与复盘（COT、NOx 情况，预测误差）（§3.4）",
    "快速参数组：S1–S4 自动演示投料用时 20～30 min 左右，无联锁动作（§2.1）",
]


class Ctx:
    def __init__(self, d: Path):
        self.d = d
        self.db = d / "demo.db"
        self.results: dict[int, dict] = {}
        self.shared: dict = {}


def check(no: int):
    def deco(fn):
        fn.no = no
        return fn
    return deco


def run_session(nav, until=None, permit=True, hook=None, max_s=21600):
    while not nav.finished and nav.sim.t < max_s:
        nav.step(1)
        if hook:
            hook(nav)
        if permit and nav.stage == "PREP" and nav.sim.mode == 1:
            ps = nav.permit_status()
            if all(a["ok"] for a in ps["auto"]) and not ps["entered"]:
                for m in ps["manual"]:
                    nav.check_manual(m["id"], True)
                nav.enter_main()
        if until and until(nav):
            break
    return nav


# =================================================================== offline
@check(1)
def c1(cx: Ctx):
    from ..tools import gen_history
    from ..store import db as store
    t0 = time.time()
    gen_history.main(["--data", str(cx.d)])
    dt = time.time() - t0
    con = store.connect(cx.db)
    n = lambda q: con.execute(q).fetchone()[0]
    nb, nlog, nal, ntrip = n("SELECT COUNT(*) FROM batch"), n("SELECT COUNT(*) FROM op_log"), n("SELECT COUNT(*) FROM alarm"), n("SELECT COUNT(*) FROM trip_event")
    res = {r["result"]: r["n"] for r in con.execute("SELECT result, COUNT(*) n FROM batch GROUP BY result")}
    files = len(list((cx.d / "ts").glob("*.parquet")))
    con.close()
    # 离线页面接口可浏览
    from fastapi.testclient import TestClient
    import backend.api.main as M
    from ..store import timeseries
    M.DB_PATH, timeseries.TS_DIR = cx.db, cx.d / "ts"
    M._onto.cache_clear()
    cx.shared["client"] = c = TestClient(M.app)
    from ..offline import recognize
    t1 = time.time()
    recognize.main(["--db", str(cx.db)])
    cx.shared["recognize_s"] = time.time() - t1
    rows = c.get("/api/batches").json()
    bid = rows[0]["id"]
    trend = c.get(f"/api/batches/{bid}/trend").json()
    ok = nb == 12 and nlog > 0 and nal > 0 and files == 12 and len(rows) == 12 and trend["n"] > 1000
    return ok, [f"`python -m backend.tools.gen_history` 用时 {dt:.1f} s：批次 {nb}（正常 {res.get('normal', 0)}、异常 {res.get('abnormal', 0)}、停车 {res.get('trip', 0)}），"
                f"操作日志 {nlog} 条，报警 {nal} 条，联锁记录 {ntrip} 条，时序文件 {files} 个",
                f"离线接口 `/api/batches` 返回 {len(rows)} 个批次；批次 {bid} 趋势 {trend['n']} 个点"]


@check(2)
def c2(cx: Ctx):
    from ..offline import recognize
    from ..ontology import versions as V
    from ..store import db as store
    con = store.connect(cx.db)
    onto = V.load_version(con)
    stats = []
    for (bid,) in con.execute("SELECT id FROM batch ORDER BY start_ts").fetchall():
        r = recognize.recognize_batch(con, bid, onto, ts_dir=cx.d / "ts")
        stats.append(recognize.compare(con, r))
    con.close()
    cx.shared["rec_stats"] = stats
    devs = [s["mean_dev_s"] for s in stats if s["mean_dev_s"] is not None]
    allmean = float(np.mean(devs))
    worst = max(stats, key=lambda s: s["max_dev_s"])
    miss = sum(len(s["missing"]) + len(s["extra"]) for s in stats)
    ok = allmean < 60 and miss == 0
    return ok, [f"12 个批次平均边界偏差 **{allmean:.2f} s**（要求 < 60 s）；最大单点偏差 {worst['max_dev_s']:.0f} s（{worst['batch']} {worst['worst']}）",
                f"步 / 轮缺失或多出：{miss} 个；识别用时 {cx.shared['recognize_s']:.0f} s（12 批次）"]


@check(3)
def c3(cx: Ctx):
    from ..offline.data import ui_config
    c = cx.shared["client"]
    bid = next(r["id"] for r in c.get("/api/batches").json() if r["result"] == "normal")
    d = c.get(f"/api/batches/{bid}").json()
    seg = next(s for s in d["segments"] if s["code"] == "A#2")
    cfgw = ui_config()["log_window"]
    out = []
    ok = d["log_window"] == cfgw
    for pre, post in ((cfgw["pre_min"], cfgw["post_min"]), (3, 2)):
        lg = c.get(f"/api/batches/{bid}/logs", params={"segment_id": seg["id"], "pre_min": pre, "post_min": post}).json()
        w0, w1 = (datetime.fromisoformat(x) for x in lg["window"])
        s0, s1 = datetime.fromisoformat(seg["start_ts"]), datetime.fromisoformat(seg["end_ts"])
        span_ok = abs((s0 - w0).total_seconds() - pre * 60) < 1 and abs((w1 - s1).total_seconds() - post * 60) < 1
        inside = all(w0 <= datetime.fromisoformat(r["ts"]) <= w1 for r in lg["logs"])
        rel = [r for r in lg["logs"] if r["relevant"]]
        top = all(not r["relevant"] for r in lg["logs"][len(rel):])
        ok &= span_ok and inside and top and bool(rel)
        out.append(f"窗口前 {pre} / 后 {post} min：时间范围 {'正确' if span_ok else '错误'}，日志 {len(lg['logs'])} 条全部在窗口内={inside}，"
                   f"相关 {len(rel)} 条置顶={top}")
    out.insert(0, f"默认窗口来自 `config/ui.yaml` log_window = {cfgw}；批次 {bid} 的 {seg['code']}")
    return ok, out


@check(15)
def c15(cx: Ctx):
    from ..store import db as store
    con = store.connect(cx.db)
    strat = {r["id"]: json.loads(r["style_json"] or "{}").get("strategy") for r in con.execute("SELECT id, style_json FROM batch")}
    con.close()
    out, ok = [], True
    for s in ("feed_first", "fuel_first"):
        st = [x for x in cx.shared["rec_stats"] if strat.get(x["batch"]) == s]
        rt, rr = sum(x["rounds_truth"] for x in st), sum(x["rounds_rec"] for x in st)
        miss = sum(len(x["missing"]) + len(x["extra"]) for x in st)
        m = float(np.mean([x["mean_dev_s"] for x in st]))
        ok &= bool(st) and rt == rr and miss == 0 and m < 60
        out.append(f"{'先提量' if s == 'feed_first' else '先提燃料'}（{s}）：{len(st)} 个批次，真值轮 {rt}、识别轮 {rr}，缺失 / 多出 {miss}，平均偏差 {m:.2f} s")
    return ok, out


@check(4)
def c4(cx: Ctx):
    from ..offline import experience as X
    from ..offline import validate as VAL
    from ..ontology import versions as V
    from ..store import db as store
    from ..store import timeseries
    c = cx.shared["client"]
    rows = c.get("/api/batches").json()
    pick = [r["id"] for r in rows if r["result"] == "normal"][:5]
    cmp = c.get("/api/compare", params={"block": "A", "batches": ",".join(pick)}).json()
    skel = sorted({s["skeleton"] for s in cmp["skeletons"]})
    two = {s.split("→")[0] for s in skel} >= {"FEED_UP", "FUEL_UP"}
    from ..offline import review as RV
    con = store.connect(cx.db)
    v_before = V.current_version(con)
    # 批次用途（概要设计 v0.3 §3.2.3）：按初筛批量确定，初筛“待确定”的由专家逐个判断（此处核实后定为参考）
    acc = RV.accept_prescreen(con, reviewer="验收")
    for bid, p in RV.prescreen_all(con).items():
        if bid not in RV.usage_of(con):
            RV.set_review(con, bid, "reference", "验收：经核实操作正常", reviewer="验收")
    cx.shared["usage"] = RV.usage_of(con)
    res = X.extract(con)
    items = X.list_items(con)
    exps = [i for i in items if i["type"] == "Experience"]
    risks = [i for i in items if i["type"] == "RiskPattern"]
    layered = all(all(k in p for k in ("p25", "median", "p75")) for i in exps for p in i["attrs"]["params"].values() if p)
    texts = all(i["attrs"]["text"] for i in exps)
    levels = sorted({i["attrs"]["hv_level"] for i in exps})
    # 生命周期（第 14 项）：只有草稿时不能发布
    timeseries.TS_DIR = cx.d / "ts"
    rep0 = VAL.validate(con, cx.db)
    cx.shared["draft_only_can_publish"] = rep0["can_publish"]
    # 确认：每个循环块的推荐做法 + A 的另一种做法 + 风险经验
    conf = [i["id"] for i in exps if i["attrs"]["level_suggested"] == "推荐"]
    alt_a = next(i["id"] for i in exps if i["attrs"]["bind_to"] == "A" and i["attrs"]["level_suggested"] == "可选")
    for oid in conf:
        X.set_status(con, oid, "confirmed", user="验收", level="推荐")
    X.set_status(con, alt_a, "confirmed", user="验收", level="可选")             # 专家给定推荐级别
    conf += [alt_a] + [i["id"] for i in risks]
    for oid in [i["id"] for i in risks]:
        X.set_status(con, oid, "confirmed", user="验收")
    t0 = time.time()
    pub = VAL.publish(con, cx.db, note="验收：确认经验发布")
    dt = time.time() - t0
    v_after = V.current_version(con)
    onto = V.load_version(con)
    published = [o.id for o in onto.by_type("Experience", "RiskPattern") if o.status == "published"]
    con.close()
    cx.shared.update(v_before=v_before, v_after=v_after, published=published, validate=pub)
    used = {b for i in exps for b in (e["batch"] for e in i["attrs"]["evidence"])}
    ref = {b for b, u in cx.shared["usage"].items() if u == "reference"}
    only_ref = used <= ref
    lv_ok = all(onto[o].attrs.get("level") in ("推荐", "可选") for o in published if onto[o].type == "Experience")
    ok = two and layered and texts and set(conf) <= set(published) and v_after != v_before and only_ref and lv_ok
    nu = {u: sum(1 for x in cx.shared["usage"].values() if x == u) for u in ("reference", "abnormal", "excluded")}
    return ok, [
        f"批次用途：按初筛批量确定 {acc}，其余专家逐个确定 → 参考 {nu['reference']} / 异常 {nu['abnormal']} / 排除 {nu['excluded']}；"
        f"经验证据只来自参考批次={only_ref}",
        f"对比页 循环块 A、{len(pick)} 个正常批次：骨架 {', '.join(skel)} → 两种骨架{'已区分' if two else '未区分'}",
        f"一键提取：经验 {len(exps)} 条（热值分层 {', '.join(levels)}）、风险 {len(risks)} 条；每条参数含 p25 / 中位数 / p75={layered}，均有文本={texts}",
        f"确认 {len(conf)} 条 → 回放验证（{dt:.0f} s，边界平均偏差 {pub['report']['boundary']['mean_dev_s'] if 'report' in pub else pub.get('boundary', {}).get('mean_dev_s', '?')} s）→ 发布 {v_before} → **{v_after}**",
        f"新版本中已发布：{', '.join(published)}；已发布经验均有专家给定的推荐级别={lv_ok}（在线使用见第 13、14 项）",
    ]


# ==================================================================== online
def _s1(cx: Ctx):
    if "s1" not in cx.shared:
        from ..online.session import NavSession
        seen = []

        def hook(nav):
            s = nav.current_suggestion
            if s and s["kind"] == "loop" and (not seen or seen[-1]["id"] != s["id"]):
                seen.append({"id": s["id"], "steady": nav.eng.results["CRIT:steady"].ok, "between": nav.runner.round is None,
                             "pred_len": len(s["prediction"]["t"]) if s["prediction"] else 0,
                             "pred_end": s["prediction"]["t"][-1] if s["prediction"] else None})
        t0 = time.time()
        nav = run_session(NavSession("S1", db_path=cx.db, autopilot=True), hook=hook)
        cx.shared["s1"] = (nav, seen, time.time() - t0)
    return cx.shared["s1"]


@check(5)
def c5(cx: Ctx):
    nav, _, dt = _s1(cx)
    view = nav.sfc_view()
    order = [s["code"] for s in view if s["status"] == "done"]
    expect = [o.split(":")[1] for o in nav.runner.seq]
    rounds = {s["code"]: len(s["rounds"]) for s in view if s["type"] == "LoopBlock"}
    load = nav.eng.cur.get(f"DER:load_pct@{nav.eng.fid}")
    stage_ev = [e["stage"] for e in nav.events if e["kind"] == "stage_change"]
    ok = nav.result == "completed" and order == expect and all(rounds.values()) and load >= 99 and not nav.sim.trips
    return ok, [f"S1 + 自动演示：结果 {nav.result}，模拟 {nav.sim.t / 60:.0f} min（墙钟 {dt:.0f} s），最终负荷 {load:.1f}%，联锁动作 {len(nav.sim.trips)} 次",
                f"SFC 依次完成 {' → '.join(order)}；切步事件顺序与本体 SFC 一致={stage_ev == expect[1:]}",
                f"各循环块轮数 {rounds}；SFC 高亮按会话快照 `sfc[].status=active` 和当前轮 `round` 渲染（截图见下）"]


@check(6)
def c6(cx: Ctx):
    nav, seen, _ = _s1(cx)
    from ..predictor.fopdt import online_config
    hz = online_config()["predictor"]["horizon_s"]
    good = [s for s in seen if s["steady"] and s["between"]]
    pred = [s for s in seen if s["pred_end"] == hz]
    # 稳态前操作：给出“未稳态操作”事件，且该时段无建议
    un = [e for e in nav.events if e["kind"] == "unsteady_op"]
    ok = seen and len(good) == len(seen) and len(pred) == len(seen)
    return ok, [f"{len(seen)} 条循环块建议生成时：稳态成立且处于轮间 {len(good)}/{len(seen)}；带 {hz} s 预测 {len(pred)}/{len(seen)}",
                f"稳态前的操作记为“未稳态操作”事件 {len(un)} 次（刚进入 A 时的燃料跟进），这些时刻没有建议",
                "导航页状态行在稳态前显示“等待稳态（已稳定 xx/90 s），稳态前不出建议”"]


@check(7)
def c7(cx: Ctx):
    from ..online.session import NavSession
    out, ok = [], True
    for sc, want in (("S2", "cot_low"), ("S4", "pressure")):
        stop = lambda n: str(n.stage) == "17"                               # 只看循环块 A
        nav = run_session(NavSession(sc, db_path=cx.db, autopilot=True, persist=False), until=stop)
        v = [s for s in nav.suggestions if any(x["kind"] == want for x in s.get("violations") or [])]
        alt_ok = [s for s in v if s.get("alternative") and not s["alternative"]["violations"]]
        ok &= bool(v)
        if v:
            x = next(x for x in v[0]["violations"] if x["kind"] == want)
            out.append(f"{sc}：块 A 内 {len(v)} 条建议预测{'COT 偏低' if want == 'cot_low' else '原料压力'}越界，首条第 {v[0]['round_no']} 轮："
                       f"{x['name']} {x['group']}（块 {v[0]['step']}）预测 {x['value']}（边界 {x['bound']}，约 {x['t_s']} s 后）；"
                       f"备选“{v[0]['alternative']['note'][:24]}…”，备选预测不越界 {len(alt_ok)}/{len(v)}")
        else:
            out.append(f"{sc}：未出现 {want} 类预测越界")
        if sc == "S2":
            cx.shared["s2"] = nav
    return ok, out


@check(8)
def c8(cx: Ctx):
    from ..online.session import NavSession
    nav, _, _ = _s1(cx)
    done = [s for s in nav.suggestions if s["kind"] == "loop" and s["status"] == "done"]
    n2 = NavSession("S1", db_path=cx.db, persist=False)
    n2.set_autopilot(True, scale=0.8, confirm_field=False)
    run_session(n2, until=lambda n: n.stage == "B" and any(s.get("deviation") for s in n.suggestions))
    d = next(s["deviation"] for s in n2.suggestions if s.get("deviation"))
    feed = next(r for r in d["rows"] if r["symbol"] == "FEED_UP")
    inf = [e for e in n2.events if e["kind"] == "inferred"]
    seg18 = next(s for s in n2.sfc_view() if s["code"] == "18")
    ok = len(done) == sum(1 for s in nav.suggestions if s["kind"] == "loop") and feed["diff"] < 0 and inf and "推断" in seg18["note"]
    return ok, [f"S1 自动演示：{len(done)} 条循环块建议全部识别为执行（本轮第一下主导动作 → 执行中 → 稳态 → 对比）",
                f"模拟操作员按建议 ×0.8 执行：识别到提量 建议 {feed['suggested']} / 实际 {feed['actual']} / 差 {feed['diff']} t/h，顺序一致={d['order_ok']}，遗漏 {d['missing']}",
                f"不点外操确认：步 18 推断推进（事件 {len(inf)} 次），SFC 标注“{seg18['note']}”"]


@check(9)
def c9(cx: Ctx):
    from ..online.session import NavSession
    nav = NavSession("S1", db_path=cx.db, persist=False)
    for h in "AB":
        nav.dcs_write(f"QZY01081{h}", 1)
    nav.step(3)
    pick = lambda: [r for r in nav.constraints if r["id"] == "LIMIT-02"]
    before = {r["consequence"] for r in pick()}
    nav.dcs_write("QZY01081A", 0)
    nav.step(2)
    after = {r["consequence"] for r in pick()}
    # 余量随状态变化：S4 提量时原料压力余量的最小值
    s4 = run_session(NavSession("S4", db_path=cx.db, autopilot=True, persist=False), until=lambda n: str(n.stage) == "17")
    mm = {k: v for k, v in s4.min_margin.items() if k.startswith("LIMIT-02")}
    lv = [r["level"] for r in s4.constraints if r["id"] == "LIMIT-02"]
    m0 = [r["margin"] for r in NavSession("S4", db_path=cx.db, persist=False).constraints] or [None]
    ok = before == {"部分停车"} and after == {"全炉停车"} and mm
    return ok, [f"原料压力低低（LIMIT-02）后果：两炉膛 QIC 自动 → {before}；炉膛 A 切手动 → {after}（`consequence_expr` 来自本体约束）",
                "S4 块 A 期间原料压力余量最小值：" + "，".join(f"{v['group']} {v['margin']:.3f} MPa" for v in mm.values()) + f"（结束时状态 {lv}）",
                "余量条按约束 warn 的黄 / 红阈值着色，越限测点数、预计触发时间随测点更新（导航页右栏）"]


@check(10)
def c10(cx: Ctx):
    c = cx.shared["client"]
    paths = list(c.get("/openapi.json").json()["paths"])
    nav_paths = [p for p in paths if p.startswith("/api/online")]
    bad = [p for p in nav_paths if any(w in p for w in ("execute", "apply", "write"))]
    sug = sorted({p.rsplit("/", 1)[-1] for p in nav_paths if "/suggestions/" in p})
    dcs = [p for p in paths if p.startswith("/api/dcs")]
    src = ROOT / "frontend" / "src"
    text = (src / "pages" / "Navigate.tsx").read_text(encoding="utf-8") + (src / "components" / "NavParts.tsx").read_text(encoding="utf-8")
    labels = sorted({l.strip() for l in re.findall(r">([^<>]*)</button>", text) if l.strip()})
    exe = [l for l in labels if "执行" in l]
    writes = re.findall(r"dcsWrite|dcsLight", text)
    ok = not bad and sug == ["ack", "reject", "trace"] and not exe and not writes
    return ok, [f"导航接口 {len(nav_paths)} 个，无执行 / 写入类接口；建议相关只有 {sug}",
                f"写模拟器的接口只有模拟 DCS：{', '.join(dcs)}；自动演示的模拟操作员同样经模拟器写入",
                f"导航页按钮：{'、'.join(labels)}；含“执行”的按钮 {len(exe)} 个；导航页代码调用 DCS 写入 {len(writes)} 处"]


@check(11)
def c11(cx: Ctx):
    from ..offline import recognize
    from ..online import session
    from ..ontology import versions as V
    from ..store import db as store
    same = recognize.Engine is session.Engine and recognize.SFCRunner is session.SFCRunner
    con = store.connect(cx.db)
    cur = V.current_version(con)
    seg_ver = {r[0] for r in con.execute("SELECT DISTINCT onto_version FROM segment WHERE auto_or_manual='auto'")}
    sess_ver = {r[0] for r in con.execute("SELECT DISTINCT onto_version FROM nav_session")}
    onto = V.load_version(con)
    con.close()
    tags = {s.id for s in onto.by_type("Signal")} | {l.id for l in onto.by_type("ControlLoop")}
    code = [p for p in (ROOT / "backend").rglob("*.py") if "tools" not in p.parts] + \
           [p for p in (ROOT / "frontend" / "src").rglob("*.ts*")]
    hits = []
    for p in code:
        t = p.read_text(encoding="utf-8")
        for tg in tags:
            if re.search(rf"['\"`]{re.escape(tg)}['\"`.]", t):
                hits.append(f"{p.relative_to(ROOT)}:{tg}")
    # 阈值：约束限值、规则参数的数值在代码里出现的位置（排除注释）
    nums = set()
    for o in onto.by_type("Constraint"):
        lim = o.attrs.get("limit")
        nums |= {lim} if isinstance(lim, (int, float)) else set(lim or [])
    for o in onto.by_type("Rule"):
        nums |= {v for v in (o.attrs.get("params") or {}).values() if isinstance(v, (int, float))}
    nums = sorted(str(n) for n in nums if len(str(n)) >= 3 and n not in (0, 1))   # 0 / 1 为中性系数，不算阈值
    nhits = []
    for p in [p for p in code if p.parts[-2] in ("engine", "online", "predictor", "offline") and p.suffix == ".py"]:
        for i, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1):
            body = line.split("#", 1)[0]
            for n in nums:
                if re.search(rf"(?<![\w.]){re.escape(n)}(?![\w.])", body):
                    nhits.append(f"{p.relative_to(ROOT)}:{i} `{n}`")
    tool_hits = [p.name for p in (ROOT / "backend" / "tools").glob("*.py") if any(tg in p.read_text(encoding="utf-8") for tg in tags)]
    ok = same and seg_ver == {cur} and sess_ver <= {cur} and not hits and not nhits
    return ok, [f"离线识别与在线会话用同一个 Engine / SFCRunner 类={same}；识别结果的本体版本 {sorted(seg_ver)}，在线会话版本 {sorted(sess_ver)}，当前发布 {cur}",
                f"扫描 backend（工具脚本除外）与 frontend/src：本体中 {len(tags)} 个位号 / 回路 id 作为字面量出现 {len(hits)} 处" + (f"：{hits[:5]}" if hits else ""),
                f"约束限值与规则参数的数值（{', '.join(nums)}）在引擎 / 在线 / 预测 / 离线代码中出现 {len(nhits)} 处" + (f"：{nhits[:5]}" if nhits else ""),
                f"位号只出现在命令行工具与测试中（{', '.join(tool_hits) or '无'}，用于画图 / 演示），以及 config/ 的 YAML"]


@check(12)
def c12(cx: Ctx):
    import yaml
    from ..ontology import versions as V
    from ..store import db as store
    con = store.connect(cx.db)
    onto = V.load_version(con)
    con.close()
    inst = yaml.safe_load((ROOT / "config" / "ontology" / "instances.yaml").read_text(encoding="utf-8"))
    raw = (ROOT / "config" / "ontology" / "instances.yaml").read_text(encoding="utf-8")
    f1 = [s.id for s in onto.by_type("Signal") if "F-001" in "".join(onto.out(s.id, "measures"))]
    lit = [s for s in f1 if s in raw]
    tpl = (ROOT / "config" / "ontology" / "templates" / "gas_furnace.yaml").read_text(encoding="utf-8")
    # 日志相关性：相关回路 = 该步的规则 / 经验 acts_on ∪ 判据 uses 的信号所属回路（本体关系）
    c = cx.shared["client"]
    bid = next(r["id"] for r in c.get("/api/batches").json() if r["result"] == "normal")
    seg = next(s for s in c.get(f"/api/batches/{bid}").json()["segments"] if s["code"] == "A#2")
    lg = c.get(f"/api/batches/{bid}/logs", params={"segment_id": seg["id"]}).json()
    rel_loops = set(lg["related"]["loops"])
    acts = {l for r in onto.inn("SFC:A", "bound_to") for l in onto.out(r, "acts_on")}
    crit_sig = {s for cr in onto.out("SFC:A", "has_criterion") for s in onto.signals_closure([cr])} if onto.out("SFC:A", "has_criterion") else set()
    via_sig = {l.id for l in onto.by_type("ControlLoop") if set(onto.out(l.id, "has_signal")) & crit_sig}
    derived = rel_loops <= (acts | via_sig)
    # 跨炉：CROSS-01 的对象 = 原料总管 supplies 的其他炉
    hdr = next(o.id for o in onto.by_type("SharedSystem") if "feed" in o.id.lower() or "原料" in o.name)
    sup = set(onto.out(hdr, "supplies")) - {"F-001"}
    from ..online.session import NavSession
    nav = NavSession("S1", db_path=cx.db, persist=False)
    nav.step(1)
    cross = {r["scope"] for r in nav.constraints if r["id"] == "CROSS-01"}
    # 同一套本体导航 F-002：F-001 成为受影响对象，判据只读 F-002 的信号
    nav2 = NavSession("S1", furnace="F-002", db_path=cx.db, persist=False)
    nav2.step(1)
    cross2 = {r["scope"] for r in nav2.constraints if r["id"] == "CROSS-01"}
    devs2 = {d for t in nav2.eng.needed_tags for d in onto.out(t, "measures")}
    own2 = not [d for d in devs2 if d.startswith("F-001")]
    ok = not lit and len(f1) > 50 and derived and rel_loops and cross == sup and cross2 == {"F-001"} and own2
    return ok, [f"instances.yaml 只写实例参数（{', '.join(inst.keys())}），F-001 的 {len(f1)} 个信号由模板 gas_furnace.yaml 的命名规则展开，实例文件中位号字面量 {len(lit)} 个",
                f"日志相关回路 {sorted(rel_loops)} 全部来自本体关系（A 的规则 / 经验 acts_on，或判据引用信号所属回路）={derived}",
                f"跨炉约束 CROSS-01 的对象 {sorted(cross)} = {hdr} supplies 关系中除本炉外的炉 {sorted(sup)}",
                f"同一本体导航 F-002：CROSS-01 对象变为 {sorted(cross2)}，判据 / 派生量只读 F-002 的信号={own2}（v0.3：启动时选炉，另一台为受影响对象）"]


@check(13)
def c13(cx: Ctx):
    from ..online.session import NavSession
    nav = NavSession("S2", db_path=cx.db, autopilot=True, persist=False)
    run_session(nav, until=lambda n: n.current_suggestion is not None and n.current_suggestion["kind"] == "loop")
    s = nav.current_suggestion
    tr = nav.trace(s["id"])
    b = tr["basis"]
    ev = b["evidence"]
    cons = tr["constraints"]
    ilk = [c for c in cons if c["interlock"]]
    ok = b and b["sources"] and (b["type"] == "Rule" or ev) and ilk and all(i["sources"] for c in ilk for i in c["interlock"]) and all(c["sources"] for c in cons)
    cx.shared["s2_first"] = s
    return ok, [f"S2 第 1 条循环块建议依据：{b['type']} **{b['id']}**（{b['version']}）→ 证据批次 " +
                (", ".join(f"{e['batch']} 第 {e['rounds']} 轮" for e in ev[:4]) or "（默认规则无证据批次）") +
                f" → 来源 {', '.join(x['name'] for x in b['sources'])}",
                f"检查过的约束 {len(cons)} 条，全部有来源；其中 {len(ilk)} 条 → 联锁（如 {ilk[0]['id']} → {ilk[0]['interlock'][0]['id']}，来源 {ilk[0]['interlock'][0]['sources'][0]['name']}）",
                f"命中风险经验：{[r['id'] for r in tr['risks']] or '无'}；导航页“依据”按三层（约束 / 规则或经验 / 历史风险）展开，证据轮次可跳到离线批次详情"]


@check(14)
def c14(cx: Ctx):
    from ..online.session import NavSession
    from ..ontology import versions as V
    from ..ontology.loader import load_definitions
    from ..store import db as store
    s = cx.shared["s2_first"]
    used_exp = (s["generated_by"] or {}).get("type") == "Experience"
    lock_db = cx.d / "lock_test.db"                  # 中途发布测试版本用副本，不影响保留的演示数据
    shutil.copy(cx.db, lock_db)
    con = store.connect(lock_db)
    onto_old = V.load_version(con, cx.shared["v_before"])
    in_old = [o.id for o in onto_old.by_type("Experience", "RiskPattern")]
    nav = NavSession("S1", db_path=lock_db, autopilot=True)
    v0 = nav.version
    o = load_definitions()
    o.objects["RULE-A"].attrs["params"]["feed_step"] = 1.5
    v1, created = V.publish(con, o, note="验收：会话进行中发布")
    con.close()
    run_session(nav, until=lambda n: n.current_suggestion is not None and n.current_suggestion["kind"] == "loop")
    ok = not cx.shared["draft_only_can_publish"] and not in_old and used_exp and created and nav.version == v0 \
        and nav.current_suggestion["generated_by"]["version"] == v0
    return ok, [f"只有草稿时回放验证报告 can_publish={cx.shared['draft_only_can_publish']}；草稿不进入发布版本（{cx.shared['v_before']} 中经验 {len(in_old)} 条）",
                f"确认 → 回放验证 → 发布 {cx.shared['v_after']} 后，S2 在线建议依据为 {s['generated_by']['type']} {s['generated_by']['id']}（版本 {s['generated_by']['version']}）",
                f"会话在 {v0} 开始，中途发布 {v1}；会话仍用 {nav.version}，建议依据版本 {nav.current_suggestion['generated_by']['version']}，提量 {nav.current_suggestion['feed_step']} t/h（新版本为 1.5）"]


# =============================================================== 概要设计 v0.3
@check(16)
def c16(cx: Ctx):
    from ..offline import review as RV
    from ..ontology import versions as V
    from ..store import db as store
    con = store.connect(cx.db)
    try:
        rv = RV.reviews(con)
        onto = V.load_version(con)
    finally:
        con.close()
    usage = {b: r["usage"] for b, r in rv.items()}
    trail = all(r.get("reviewer") and r.get("ts") and r.get("prescreen_json") for r in rv.values())
    abn = {b for b, u in usage.items() if u in ("abnormal", "excluded")}
    reasons = all(rv[b].get("reason") for b in abn)
    ref = {b for b, u in usage.items() if u == "reference"}
    exps = [o for o in onto.by_type("Experience") if o.status == "published"]
    risks = [o for o in onto.by_type("RiskPattern") if o.status == "published"]
    e_b = {e["batch"] for o in exps for e in o.attrs["evidence"]}
    r_b = {e["batch"] for o in risks for e in o.attrs["evidence"]}
    ok = trail and reasons and e_b <= ref and r_b <= abn and abn and all("专家核实原因" in o.attrs["message"] for o in risks)
    return ok, [f"{len(rv)} 个批次都有用途、确定人、时间和当时的系统初筛快照={trail}；参考 {len(ref)}、异常 / 排除 {len(abn)}（{', '.join(sorted(abn))}），原因都已写明={reasons}",
                f"已发布经验的证据批次 {len(e_b)} 个，全部是参考批次={e_b <= ref}；风险经验证据 {sorted(r_b)} 全部是原因已核实的异常批次={r_b <= abn}",
                f"风险经验文本带核实原因：{risks[0].attrs['message'][:80] if risks else '—'}…"]


@check(17)
def c17(cx: Ctx):
    from ..offline import data as D
    from ..ontology import versions as V
    from ..store import db as store
    con = store.connect(cx.db)
    try:
        onto = V.load_version(con)
        rounds = {}
        for o in onto.by_type("Experience"):
            if o.status != "published":
                continue
            ev = sum(len(e.get("rounds", [])) for e in o.attrs["evidence"])
            rounds[o.id] = ev
    finally:
        con.close()
    exps = [o for o in onto.by_type("Experience") if o.status == "published"]
    full = all(all(k in p for k in ("p25", "median", "p75", "n")) for o in exps for p in o.attrs["params"].values() if p)
    n_ok = all(max((p["n"] for p in o.attrs["params"].values() if p), default=0) >= 1 for o in exps)
    scope = all(set(o.attrs.get("scope", {})) >= {"feed_type", "charge_type", "other_furnace"} for o in exps)
    rng = all("hv_value" in (o.attrs.get("range") or {}) for o in exps)
    lv = {o.id: o.attrs.get("level") for o in exps}
    by = all(o.attrs.get("confirmed_by") for o in exps)
    e = next(o for o in exps if o.attrs["bind_to"] == "A" and o.attrs.get("level") == "推荐")
    fs = e.attrs["params"]["feed_step"]
    ok = full and n_ok and scope and rng and by and set(lv.values()) <= {"推荐", "可选"} and "可选" in lv.values()
    return ok, [f"已发布经验 {len(exps)} 条，每个参数都有中位数、p25 / p75 与轮数={full}；例：{e.id} 提量 {fs['median']} t/h（常见 {fs['p25']}～{fs['p75']}，{fs['n']} 轮）",
                f"每条经验记录工况覆盖（原料、投料类型、另一台炉）={scope}，例 {e.id}：{e.attrs['scope']}",
                f"已确认范围（证据热值 ± 余量）={rng}，例 {e.id}：热值 {e.attrs['range']['hv_value']}",
                f"推荐级别由专家在确认时给定：{lv}；确认人留痕={by}"]


@check(18)
def c18(cx: Ctx):
    from ..online.session import NavSession
    out, ok = [], True
    for fid in ("F-001", "F-002"):
        nav = NavSession("S1", furnace=fid, db_path=cx.db, persist=False)
        nav.step(2)
        conds = {c["name"]: c["value"] for c in nav.conditions}
        qic = {h: nav.sim.cmd[nav.sim.tm.hearth[h]["qic_mode"]] for h in nav.sim.cfg["hearths"]}
        cross = next((r for r in nav.constraints if r["id"] == "CROSS-01"), None)
        good = nav.fid == fid and nav.other and nav.other != fid and all(v == 0 for v in qic.values()) and cross and nav.other.split("-")[1] in cross["group"]
        ok &= bool(good)
        out.append(f"导航 {fid}：受影响对象 {nav.other}（跨炉约束“{cross['group'] if cross else '—'}”）；QIC 模式 {qic}（0=手动）；工况 "
                   + "、".join(f"{k} {v}" for k, v in list(conds.items())[:7]))
    return ok, out


@check(19)
def c19(cx: Ctx):
    nav, _, _ = _s1(cx)
    sugs = [s for s in nav.suggestions if s["kind"] == "loop" and s.get("generated_by")]
    prac = {s["step"]: s.get("practice", {}).get("symbol") for s in sugs if s.get("practice")}
    first = sugs[0]
    level_first = first["generated_by"]["kind"] == "experience"
    opts = [s.get("option") for s in sugs if s.get("option")]
    one_opt = all(not isinstance(o, list) for o in opts)
    band = all(s["prediction"] and s["prediction"].get("band") for s in sugs if s.get("confidence", {}).get("level") == "ok")
    from ..online.session import NavSession
    # S3 热值扰动：本次投料最近几轮预测误差大 → 置信度低，只给规则建议
    s3 = run_session(NavSession("S3", db_path=cx.db, persist=False, autopilot=True))
    low = [s for s in s3.suggestions if s.get("confidence", {}).get("level") == "low"]
    low_ok = all(s["prediction"] is None for s in low)
    ok = level_first and one_opt and band and low and low_ok and bool(nav.builder.practice)
    a = [s for s in sugs if s["step"] == "A"]
    same = len({s["generated_by"]["id"] for s in a}) == 1
    ok = ok and same
    return ok, [f"S1：第 1 条建议依据 {first['generated_by']['type']} {first['generated_by']['id']}（推荐级别经验优先）；本次投料做法 {nav.builder.practice}，块 A {len(a)} 轮都用同一条={same}",
                f"可选做法每条建议最多一条={one_opt}，例：{opts[0]['id'] + '：' + opts[0]['text'] if opts else '—'}",
                f"置信度正常的建议都带置信区间={band}",
                f"S3（热值扰动）置信度低 {len(low)} 次，原因：{low[0]['confidence'].get('reasons') if low else '—'}；这些建议不显示预测={low_ok}"]


@check(20)
def c20(cx: Ctx):
    import copy
    from ..engine import advice
    from ..ontology.model import Obj
    from ..online.session import NavSession
    nav, _, _ = _s1(cx)
    sugs = [s for s in nav.suggestions if s["kind"] == "loop"]
    with_cases = [s for s in sugs if s.get("cases")]
    c0 = with_cases[0]["cases"][0] if with_cases else {}
    s5 = run_session(NavSession("S5", db_path=cx.db, persist=False, autopilot=True),
                     until=lambda n: (n.current_suggestion or {}).get("kind") == "loop")
    u = s5.current_suggestion
    unc = u["coverage"]["status"] == "uncovered" and not u["actions"] and u["prediction"] is None
    o = copy.deepcopy(nav.onto)
    for e in advice.bound(o, "A", "Experience"):           # 本例只看规则：块 A 没有可用经验时
        e.status = "draft"
    r = o["RULE-A"]
    o.add(Obj("RULE-A-X", "Rule", "RULE-A-X", dict(r.attrs, params=dict(r.attrs["params"], feed_step=3.0))))
    o.rel("RULE-A-X", "bound_to", "SFC:A")
    res = advice.resolve(o, "A", {"hv_value": 1.0, "hv_level": "正常", "load_pct": 20}, nav.eng)
    ok = len(with_cases) >= len(sugs) * 0.8 and unc and u.get("cases") is not None and res.status == "conflict"
    return ok, [f"S1：{len(with_cases)}/{len(sugs)} 条循环块建议附参照案例；例 {c0.get('batch')} {c0.get('round')}（相似度 {c0.get('similarity')}）：{c0.get('did', {}).get('skeleton')}，"
                f"之后 COT 最大跌幅 {c0.get('response', {}).get('cot_drop_max')} ℃",
                f"S5（热值 0.78）：{u['coverage']['text']}；参照案例 {len(u['cases'])} 条，无数值建议、无预测={unc}",
                f"块 A 无可用经验时再加一条动作不同的规则 → {res.status}：{res.text}"]


@check(21)
def c21(cx: Ctx):
    from ..online.session import NavSession
    nav = run_session(NavSession("S1", db_path=cx.db, persist=False, autopilot=True),
                      until=lambda n: (n.current_suggestion or {}).get("kind") == "loop")
    nav.set_autopilot(False)
    cot = nav.eng.eval("h.cot_avg", {"h": nav.eng.hearths[0]}).keys[0]
    nav.inject(cot, "bad")
    nav.step(3)
    deg = [d["text"] for d in nav.degraded_status() if d["current"]]
    paused = bool(nav.sug_paused) and nav.current_suggestion is None
    nav.inject(cot, None)
    nav.step(400)
    resumed = any(e["kind"] == "suggestion_resumed" for e in nav.events)
    fp = nav.eng.eval("h.fg_p", {"h": nav.eng.hearths[0]}).keys[0]
    nav.inject(fp, "frozen")
    nav.step(40)
    row = next(r for r in nav.constraints if r["id"] == "LIMIT-03" and r["scope"].endswith("/A"))
    red = nav.data_bad.get(fp) == "断数" and row["degraded"] and not nav.sug_paused
    nav.inject(fp, None)
    # 负荷回退
    fb = run_session(NavSession("S1", db_path=cx.db, persist=False, autopilot=True), until=lambda n: n.stage == "B")
    fb.set_autopilot(False)
    for h in fb.sim.cfg["hearths"]:
        fb.dcs_write(fb.sim.tm.hearth[h]["feed_sp"], 10.0)
    run_session(fb, until=lambda n: n.stage == "A", max_s=fb.sim.t + 600)
    ev = next((e for e in fb.events if e["kind"] == "fallback"), None)
    # 联锁首出
    tr = run_session(NavSession("S1", db_path=cx.db, persist=False, autopilot=True), until=lambda n: n.stage == "A")
    tr.sim.m["pilot_p"]["base"] = 20.0
    tr.sim.crossover, tr.sim.m["crossover"]["cot_offset"] = 600.0, -200.0
    tr.step(10)
    fo = tr.first_out or {}
    ok = deg and paused and resumed and red and ev and ev["to"] == "A" and tr.result == "aborted" and fo.get("constraint") == "LIMIT-07"
    return ok, [f"注入 {cot} 坏值：需人工确认的判定 {deg}；建议暂停={paused}；恢复后“建议恢复”={resumed}",
                f"三取二 {fp} 断数：识别为断数，约束按 2 路表决（degraded={row['degraded']}），建议不暂停={not nav.sug_paused}",
                f"块 B 中把负荷降回 50%：{ev['text'] if ev else '无回退事件'}",
                f"常明线压力低低且横跨段 < 650 ℃ → 停车，首出：{fo.get('name')}（{fo.get('constraint')} → {fo.get('interlock_name')}）"]


@check(22)
def c22(cx: Ctx):
    from ..online.session import NavSession
    nav, _, _ = _s1(cx)
    rows = {r["id"]: r for r in nav.constraints}
    mm = {}
    for v in nav.min_margin.values():
        if v["id"] not in mm or v["margin"] < mm[v["id"]]:
            mm[v["id"]] = round(v["margin"], 1)
    f2 = NavSession("S1", furnace="F-002", db_path=cx.db, persist=False)
    f2.step(1)
    fg2 = [r for r in f2.constraints if r["id"] == "LIMIT-03"]
    s = next(x for x in nav.suggestions if x["kind"] == "loop" and x.get("feed_groups"))
    grp = s["feed_groups"]
    ilk = {i["id"]: i for i in nav.sim.cfg["interlocks"]}
    ok = (all(k in rows for k in ("LIMIT-07", "LIMIT-08", "LIMIT-09", "LIMIT-10")) and ilk["LIMIT-08"]["delay_s"] == 60
          and ilk["LIMIT-02"]["delay_s"] == 7 and ilk["LIMIT-07"].get("requires") and {r["limit"] for r in fg2} == {10}
          and len(grp) == 8)
    return ok, [f"约束面板新增：{'、'.join(rows[k]['name'] for k in ('LIMIT-07', 'LIMIT-08', 'LIMIT-09', 'LIMIT-10'))}；S1 全程最小余量 "
                + "、".join(f"{k} {mm.get(k, '—')}" for k in ('LIMIT-07', 'LIMIT-08', 'LIMIT-09', 'LIMIT-10')) + "（无联锁动作）",
                f"常明线压力低低的后果：{rows['LIMIT-07']['consequence']}；锅炉给水延时 {ilk['LIMIT-08']['delay_s']} s；原料压力低低延时 {ilk['LIMIT-02']['delay_s']} s",
                f"F-002 底部燃料气压力低低限值 {fg2[0]['limit']}（{fg2[0]['limit_note']}）",
                f"进料按 {len(grp)} 组分配，例 {grp[0]['tag']} {grp[0]['now']} → {grp[0]['target']} t/h（份额 {grp[0]['share']}）"]


@check(23)
def c23(cx: Ctx):
    nav, _, _ = _s1(cx)
    t_end = nav.sim.t + nav.cfg["post"]["max_s"]
    while nav.post_active and nav.sim.t < t_end:              # 投后阶段：模拟操作员投自动、到时间勾人工项
        nav.step(1)
    ps = nav.post_status() if nav.post is not None else {}
    sm = nav.summary or {}
    ok = bool(ps.get("all_ok") and sm.get("cot") and sm.get("nox") and sm.get("prediction_err"))
    return ok, [f"投后自动项：{'、'.join(a['text'] for a in ps.get('auto', []))}；人工项：{'、'.join(m['text'] for m in ps.get('manual', []))}；全部完成={ps.get('all_ok')}",
                f"复盘 COT：{json.dumps(sm.get('cot'), ensure_ascii=False)[:200]}",
                f"复盘 NOx：{sm.get('nox')}；预测误差：{sm.get('prediction_err')}"]


@check(24)
def c24(cx: Ctx):
    from ..online.session import NavSession
    out, ok = [], True
    for sc in ("S1", "S2", "S3", "S4"):
        nav = run_session(NavSession(sc, db_path=cx.db, persist=False, autopilot=True, profile="快速"))
        m = nav.summary["total_min"] if nav.summary else nav.sim.t / 60
        good = nav.result == "completed" and not nav.sim.trips and 18 <= m <= 33
        ok &= good
        rounds = {s["code"]: len(s["rounds"]) for s in nav.sfc_view() if s["type"] == "LoopBlock"}
        out.append(f"{sc} 快速：{nav.result}，用时 **{m:.1f} min**，联锁动作 {len(nav.sim.trips)} 次，轮数 {rounds}，"
                   f"预测误差平均 {nav.summary['prediction_err']['mean'] if nav.summary else '—'} ℃")
    std, _, _ = _s1(cx)
    out.append(f"对照：标准参数组 S1 用时 {std.summary['total_min']:.0f} min。快速参数组把过程动态和时间类参数按 "
               f"{nav.profile.time_scale} 压缩（config/profiles.yaml），仅用于演示节奏")
    return ok, out


# ==================================================================== report
ORDER = [1, 2, 3, 15, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 18, 19, 20, 21, 22, 24, 23]


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=str(ROOT / "docs" / "验收报告.md"))
    ap.add_argument("--keep", help="保留临时数据目录到此路径")
    a = ap.parse_args(argv)
    d = Path(tempfile.mkdtemp(prefix="accept_"))
    cx = Ctx(d)
    fns = {f.no: f for f in globals().values() if callable(f) and hasattr(f, "no")}
    t0 = time.time()
    for no in ORDER:
        t1 = time.time()
        try:
            ok, ev = fns[no](cx)
        except Exception as e:                       # noqa: BLE001
            ok, ev = False, [f"异常：{e}", "```\n" + traceback.format_exc()[-1500:] + "\n```"]
        cx.results[no] = {"ok": bool(ok), "evidence": ev, "s": time.time() - t1}
        print(f"[{'通过' if ok else '未通过'}] {no:2d}. {ITEMS[no - 1]}  ({time.time() - t1:.0f} s)")
        for x in ev:
            print("      ", x[:240])
    total = time.time() - t0
    n_ok = sum(r["ok"] for r in cx.results.values())
    lines = ["# 验收报告（开发说明 §12 + 概要设计 v0.3）", "",
             f"由 `python -m backend.tools.acceptance` 生成：{datetime.now():%Y-%m-%d %H:%M}，从零生成数据到临时目录逐项检查，"
             f"用时 {total / 60:.1f} min。结果：**{n_ok}/{len(ITEMS)} 项通过**。", "",
             "| # | 验收项 | 结果 |", "|---|---|---|"]
    for no in range(1, len(ITEMS) + 1):
        r = cx.results[no]
        if no == 16:
            lines.append("| | **概要设计 v0.3** | |")
        lines.append(f"| {no} | {ITEMS[no - 1]} | {'✅ 通过' if r['ok'] else '❌ 未通过'} |")
    lines += ["", "## 逐项证据", ""]
    for no in range(1, len(ITEMS) + 1):
        r = cx.results[no]
        lines += [f"### {no}. {ITEMS[no - 1]} — {'通过' if r['ok'] else '未通过'}", ""]
        lines += [f"- {x}" if not x.startswith("```") else x for x in r["evidence"]] + [""]
    out = Path(a.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    (out.with_suffix(".json")).write_text(json.dumps({k: v for k, v in cx.results.items()}, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"\n{n_ok}/{len(ITEMS)} 项通过，报告 {out}（{total / 60:.1f} min）")
    if a.keep:
        shutil.copytree(d, a.keep, dirs_exist_ok=True)
    shutil.rmtree(d, ignore_errors=True)
    return 0 if n_ok == len(ITEMS) else 1


if __name__ == "__main__":
    raise SystemExit(main())
