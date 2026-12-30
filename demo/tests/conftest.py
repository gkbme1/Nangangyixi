import pytest

from backend.offline import setup
from backend.store import db as store
from backend.store import timeseries
from backend.tools import gen_history


@pytest.fixture(scope="session", autouse=True)
def own_extract_setup(tmp_path_factory):
    """测试不读、也不改本机保存的“提取设置”。"""
    f, mp = tmp_path_factory.mktemp("setup") / "extract.local.yaml", pytest.MonkeyPatch()
    mp.setattr(setup, "file", lambda: f)
    yield f
    mp.undo()


@pytest.fixture(scope="session")
def history_data(tmp_path_factory):
    """一次生成 12 个历史批次（约 10 s），供各测试模块共用。"""
    d = tmp_path_factory.mktemp("data")
    gen_history.main(["--data", str(d)])
    old, timeseries.TS_DIR = timeseries.TS_DIR, d / "ts"     # 只读本次生成的时序文件，不读本地 data/ts
    con = store.connect(d / "demo.db")
    yield d, con
    con.close()
    timeseries.TS_DIR = old
