"""SQLite business store (开发说明 §5.2). All tables are created up front;
later steps (recognition, ontology, online) fill the ones still empty."""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

from .. import paths

DATA_DIR = paths.data_dir()

SCHEMA = """
CREATE TABLE IF NOT EXISTS batch (
  id TEXT PRIMARY KEY, furnace TEXT, start_ts TEXT, end_ts TEXT,
  result TEXT,                 -- normal / trip / abnormal
  trip_cause TEXT, hv REAL, hv_level TEXT,
  strategy_label TEXT,         -- 自动识别或人工
  scenario_kind TEXT,          -- 剧本标签（仅 Demo，用于验收）
  style_json TEXT, stats_json TEXT,
  window_start_ts TEXT, window_end_ts TEXT,  -- 含前后热备 / 满负荷段的数据范围
  cond_json TEXT               -- 工况标签：原料、投料类型、另一台炉状态（概要设计 v0.3 §3.2.3）
);
-- 批次用途（概要设计 v0.3 §3.2.3）：系统初筛 + 专家确定，留痕
CREATE TABLE IF NOT EXISTS batch_review (
  batch_id TEXT PRIMARY KEY,
  usage TEXT,                  -- reference 参考 / abnormal 异常 / excluded 排除 / pending 待确定
  reason TEXT, reviewer TEXT, ts TEXT,
  prescreen_json TEXT          -- 确定时看到的系统初筛意见（快照）
);
CREATE TABLE IF NOT EXISTS op_log (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, tag TEXT, action TEXT,
  old_value REAL, new_value REAL, actor TEXT, source TEXT, note TEXT,
  batch_id TEXT, loop_ref TEXT, symbol TEXT, suggestion_id INTEGER
);
CREATE INDEX IF NOT EXISTS ix_op_log_ts ON op_log(ts);
CREATE INDEX IF NOT EXISTS ix_op_log_batch ON op_log(batch_id);
CREATE TABLE IF NOT EXISTS alarm (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts_on TEXT, ts_off TEXT, tag TEXT, type TEXT,
  limit_value REAL, value REAL, batch_id TEXT
);
CREATE TABLE IF NOT EXISTS trip_event (
  id INTEGER PRIMARY KEY AUTOINCREMENT, ts TEXT, interlock TEXT, code INTEGER, name TEXT,
  kind TEXT, value REAL, first_out INTEGER, batch_id TEXT
);
-- 识别结果（步骤 4 写入）
CREATE TABLE IF NOT EXISTS segment (
  id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT, kind TEXT, code TEXT, parent TEXT,
  start_ts TEXT, end_ts TEXT, auto_or_manual TEXT, instance_of TEXT, onto_version TEXT
);
-- 剧本真值（模拟操作员记录），用于识别验收
CREATE TABLE IF NOT EXISTS truth_segment (
  id INTEGER PRIMARY KEY AUTOINCREMENT, batch_id TEXT, kind TEXT, code TEXT, parent TEXT,
  start_ts TEXT, end_ts TEXT, note TEXT
);
CREATE TABLE IF NOT EXISTS annotation (
  id INTEGER PRIMARY KEY AUTOINCREMENT, op_log_id INTEGER, segment_id INTEGER,
  label TEXT, note TEXT, user TEXT, ts TEXT
);
-- 专家改过的操作作用范围（阶段级 / 单轮级 / 事件级），重新提取时沿用
CREATE TABLE IF NOT EXISTS op_scope (
  key TEXT PRIMARY KEY, scope TEXT, user TEXT, ts TEXT
);
CREATE TABLE IF NOT EXISTS onto_object (
  id TEXT, version TEXT, type TEXT, data_json TEXT, status TEXT, PRIMARY KEY (id, version)
);
CREATE TABLE IF NOT EXISTS onto_relation (
  src TEXT, rel TEXT, dst TEXT, version TEXT
);
CREATE TABLE IF NOT EXISTS onto_version (
  version TEXT PRIMARY KEY, created_ts TEXT, status TEXT, note TEXT, diff_json TEXT
);
CREATE TABLE IF NOT EXISTS nav_session (
  id INTEGER PRIMARY KEY AUTOINCREMENT, start_ts TEXT, end_ts TEXT, result TEXT, onto_version TEXT, scenario TEXT,
  furnace TEXT, profile TEXT
);
CREATE TABLE IF NOT EXISTS suggestion (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, ts TEXT, step_code TEXT, round_no INTEGER,
  actions_json TEXT, generated_by TEXT, checked_by_json TEXT, risk_hits_json TEXT,
  prediction_json TEXT, violation_json TEXT, status TEXT
);
CREATE TABLE IF NOT EXISTS event (
  id INTEGER PRIMARY KEY AUTOINCREMENT, session_id INTEGER, ts TEXT, kind TEXT, payload_json TEXT
);
"""


def connect(path: str | Path | None = None) -> sqlite3.Connection:
    path = Path(path) if path else DATA_DIR / "demo.db"
    path.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(path)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(batch)")}
    if "cond_json" not in cols:                       # 旧数据库补列
        con.execute("ALTER TABLE batch ADD COLUMN cond_json TEXT")
        con.commit()
    if "furnace" not in {r[1] for r in con.execute("PRAGMA table_info(nav_session)")}:
        con.execute("ALTER TABLE nav_session ADD COLUMN furnace TEXT")
    if "profile" not in {r[1] for r in con.execute("PRAGMA table_info(nav_session)")}:
        con.execute("ALTER TABLE nav_session ADD COLUMN profile TEXT")
        con.commit()
    return con


BATCH_TABLES = ("batch", "op_log", "alarm", "trip_event", "truth_segment", "segment", "annotation", "batch_review")


def clear_batches(con: sqlite3.Connection) -> None:
    for t in BATCH_TABLES:
        con.execute(f"DELETE FROM {t}")
    con.commit()


def clear_all(con: sqlite3.Connection) -> None:
    """清空全部业务数据（含标注、经验、本体版本、导航会话），表结构保留。"""
    for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall():
        con.execute(f"DELETE FROM {r['name']}")          # 含 sqlite_sequence：编号从头开始
    con.commit()


def _ts(x):
    return None if x is None else str(x)


def save_batch(con: sqlite3.Connection, batch: dict, op_log, alarms, trips, truth) -> None:
    """op_log/alarms/trips: simulator records; truth: OperatorBot.truth()."""
    bid = batch["id"]
    con.execute("DELETE FROM batch WHERE id=?", (bid,))
    for t in ("op_log", "alarm", "trip_event", "truth_segment"):
        con.execute(f"DELETE FROM {t} WHERE batch_id=?", (bid,))
    con.execute(
        "INSERT INTO batch (id, furnace, start_ts, end_ts, result, trip_cause, hv, hv_level, strategy_label, scenario_kind, "
        "style_json, stats_json, window_start_ts, window_end_ts, cond_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (bid, batch["furnace"], _ts(batch["start_ts"]), _ts(batch["end_ts"]), batch["result"],
         batch.get("trip_cause"), batch["hv"], batch["hv_level"], batch.get("strategy_label"),
         batch.get("scenario_kind"), json.dumps(batch.get("style", {}), ensure_ascii=False),
         json.dumps(batch.get("stats", {}), ensure_ascii=False, default=str),
         _ts(batch["window_start_ts"]), _ts(batch["window_end_ts"]),
         json.dumps(batch.get("conditions", {}), ensure_ascii=False)))
    con.executemany(
        "INSERT INTO op_log (ts, tag, action, old_value, new_value, actor, source, note, batch_id) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        [(_ts(e.ts), e.tag, e.action, e.old_value, e.new_value, e.actor, e.source, e.note, bid) for e in op_log])
    con.executemany(
        "INSERT INTO alarm (ts_on, ts_off, tag, type, limit_value, value, batch_id) VALUES (?,?,?,?,?,?,?)",
        [(_ts(a.ts_on), _ts(a.ts_off), a.tag, a.type, a.limit, a.value, bid) for a in alarms])
    con.executemany(
        "INSERT INTO trip_event (ts, interlock, code, name, kind, value, first_out, batch_id) VALUES (?,?,?,?,?,?,?,?)",
        [(_ts(x.ts), x.interlock, x.code, x.name, x.kind, x.value, int(x.first_out), bid) for x in trips])
    con.executemany(
        "INSERT INTO truth_segment (batch_id, kind, code, parent, start_ts, end_ts, note) VALUES (?,?,?,?,?,?,?)",
        [(bid, s["kind"], s["code"], s["parent"], _ts(s["start_ts"]), _ts(s["end_ts"]), s["note"])
         for s in truth if s["start_ts"] is not None])
    con.commit()
