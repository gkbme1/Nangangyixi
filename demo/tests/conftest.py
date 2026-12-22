import pytest

from backend.store import db as store
from backend.tools import gen_history


@pytest.fixture(scope="session")
def history_data(tmp_path_factory):
    """一次生成 12 个历史批次（约 10 s），供各测试模块共用。"""
    d = tmp_path_factory.mktemp("data")
    gen_history.main(["--data", str(d)])
    con = store.connect(d / "demo.db")
    yield d, con
    con.close()
