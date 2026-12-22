"""Step 2: 12 historical batches + storage (开发说明 §4.3, §5, §12 第 1 条)."""
from datetime import datetime

import pandas as pd
import pytest

from backend.store import db as store
from backend.store.timeseries import read_wide
from backend.tools import gen_history


@pytest.fixture(scope="module")
def data(tmp_path_factory):
    d = tmp_path_factory.mktemp("data")
    gen_history.main(["--data", str(d)])
    con = store.connect(d / "demo.db")
    yield d, con
    con.close()


def q(con, sql, *a):
    return [dict(r) for r in con.execute(sql, a)]


def test_twelve_batches_per_script(data):
    _, con = data
    b = q(con, "SELECT * FROM batch ORDER BY start_ts")
    assert len(b) == 12
    res = [x["result"] for x in b]
    assert res.count("trip") == 1 and res.count("abnormal") == 1 and res.count("normal") == 10
    assert sum("fuel_first" in x["style_json"] for x in b) == 3
    assert sum(x["hv"] == 0.90 for x in b) == 2
    span = datetime.fromisoformat(b[-1]["start_ts"]) - datetime.fromisoformat(b[0]["start_ts"])
    assert 600 < span.days < 760                       # 分布在过去约 2 年


def test_trip_batch_is_full_trip_on_feed_pressure(data):
    _, con = data
    b = q(con, "SELECT * FROM batch WHERE result='trip'")[0]
    assert b["trip_cause"] == "原料压力低低"
    t = q(con, "SELECT * FROM trip_event WHERE batch_id=? AND first_out=1", b["id"])[0]
    assert t["kind"] == "full" and t["code"] == 2


def test_mistake_batch_cot_below_760_with_rework(data):
    _, con = data
    b = q(con, "SELECT * FROM batch WHERE result='abnormal'")[0]
    import json
    assert json.loads(b["stats_json"])["cot_min"] < 760
    assert q(con, "SELECT 1 FROM op_log WHERE batch_id=? AND note LIKE '返工%'", b["id"])


def test_truth_segments_contiguous_and_rounds_start_on_leading_action(data):
    _, con = data
    for b in q(con, "SELECT id, result FROM batch WHERE result != 'trip'"):
        segs = q(con, "SELECT * FROM truth_segment WHERE batch_id=? ORDER BY start_ts, id", b["id"])
        main = [s for s in segs if s["kind"] != "round"]
        assert [s["code"] for s in main] == ["PREP", "13", "A", "17", "18", "B", "19", "C", "D", "21"]
        for x, y in zip(main, main[1:]):
            assert x["end_ts"] == y["start_ts"]
        for r in (s for s in segs if s["kind"] == "round"):
            blk = next(s for s in main if s["code"] == r["parent"])
            assert blk["start_ts"] <= r["start_ts"] < r["end_ts"] <= blk["end_ts"]
            lead = q(con, "SELECT tag FROM op_log WHERE batch_id=? AND ts=? AND action IN ('SP','OP')",
                     b["id"], r["start_ts"])
            assert any(t["tag"].startswith(("FIC01000", "QIC01081")) for t in lead), r


def test_op_log_has_field_irrelevant_and_ack_entries(data):
    _, con = data
    bid = q(con, "SELECT id FROM batch WHERE result='normal' LIMIT 1")[0]["id"]
    logs = q(con, "SELECT * FROM op_log WHERE batch_id=?", bid)
    assert sum(l["source"] == "现场" for l in logs) == 48               # 24 支 × 2 炉膛
    assert any(l["tag"].startswith(("LIC3", "FIC2", "PIC4", "TIC5", "HV7", "FIC02")) for l in logs)
    assert all(l["action"] in {"SP", "OP", "MODE", "OPEN", "CLOSE", "CONFIRM", "NOTIFY", "ACK"} for l in logs)


def test_parquet_long_format_and_filtered_read(data):
    d, con = data
    b = q(con, "SELECT * FROM batch LIMIT 1")[0]
    long = pd.read_parquet(d / "ts" / f"{b['id']}.parquet")
    assert list(long.columns) == ["ts", "tag", "value", "quality"]
    assert not long["tag"].astype(str).str.startswith("SIM.").any()     # 内部真值不进 DCS 时序
    s, e = pd.Timestamp(b["start_ts"]), pd.Timestamp(b["start_ts"]) + pd.Timedelta(minutes=10)
    w = read_wide(b["id"], ["FIC01000A.PV", "TIC01000A.PV"], s, e, ts_dir=d / "ts")
    assert list(w.columns) == ["FIC01000A.PV", "TIC01000A.PV"] and len(w) == 601
