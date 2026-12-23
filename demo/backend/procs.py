"""进程与日志辅助：父进程监视、子进程清理、日志脱敏。"""
from __future__ import annotations

import logging
import os
import re
import threading
import time


class RedactToken(logging.Filter):
    """WebSocket 地址带 ?token=，uvicorn 会原样写日志；入日志前去掉。"""
    _re = re.compile(r"(token=)[^&\s\"']+")

    def filter(self, rec: logging.LogRecord) -> bool:
        msg = rec.getMessage()
        if "token=" in msg:
            rec.msg, rec.args = self._re.sub(r"\1***", msg), None
        return True


def kill_children() -> None:
    import psutil
    for c in psutil.Process().children(recursive=True):
        try:
            c.kill()
        except psutil.Error:
            pass


def exit_now(code: int = 0) -> None:
    """立即退出，并带走批次生成 / 回放验证的子进程，不留残留。"""
    try:
        kill_children()
    finally:
        os._exit(code)


def watch_parent(pid: int) -> None:
    """父进程消失就退出。连同创建时间一起比较，避免进程号被系统复用后误判。"""
    import psutil

    def born():
        try:
            p = psutil.Process(pid)
            return None if p.status() == psutil.STATUS_ZOMBIE else p.create_time()
        except psutil.NoSuchProcess:
            return None
        except psutil.AccessDenied:
            return -1

    t0 = born()

    def loop():
        while True:
            if t0 is None or born() != t0:
                exit_now(0)
            time.sleep(1)

    threading.Thread(target=loop, daemon=True, name="watch-parent").start()


def pool_worker_init(pid: int) -> None:
    """进程池子进程的初始化：主进程没了就退出（否则会一直等任务）。"""
    watch_parent(pid)
