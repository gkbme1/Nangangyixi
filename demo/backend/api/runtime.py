"""服务运行状态：首次启动的演示数据生成（后台、带进度）、恢复演示数据 / 默认配置、停止（桌面化打包说明 §3.3、§3.5）。"""
from __future__ import annotations

import logging
import threading

from .. import paths
from ..store import db as store
from ..store import timeseries

log = logging.getLogger("feednav")


class Runtime:
    def __init__(self):
        self.status = "ok"                  # ok / initializing / error
        self.progress = 100
        self.message = ""
        self.on_shutdown = None             # run_server 注入
        self._mu = threading.Lock()

    # ------------------------------------------------------------ 演示数据
    @property
    def _marker(self):
        """生成期间存在；中途被关掉时留下，下次启动重新生成。"""
        return store.DATA_DIR / ".initializing"

    def needs_init(self) -> bool:
        from ..ontology import versions as V
        if self._marker.exists():
            return True
        con = store.connect()
        try:
            return V.current_version(con) is None or con.execute("SELECT COUNT(*) FROM batch").fetchone()[0] == 0
        finally:
            con.close()

    def initialize(self, force: bool = False) -> bool:
        """同步执行；force = 清空业务数据后重新生成。返回是否成功。"""
        from ..offline.recognize import recognize_all
        from ..tools.gen_history import generate
        try:
            if not (force or self.needs_init()):
                self.status, self.progress = "ok", 100
                return True
            self.status, self.progress, self.message = "initializing", 0, "正在生成历史批次"
            log.info("开始生成演示数据")
            self._marker.parent.mkdir(parents=True, exist_ok=True)
            self._marker.touch()
            con = store.connect()
            try:
                store.clear_all(con)
            finally:
                con.close()
            for f in timeseries.TS_DIR.glob("*.parquet"):
                f.unlink()
            self.clear_caches()

            def step(base: int, span: int):
                return lambda i, n: setattr(self, "progress", base + int(span * i / n))

            generate(store.DATA_DIR, progress=step(0, 60))
            self.message = "正在识别批次"
            con = store.connect()
            try:
                for _ in recognize_all(con, ts_dir=timeseries.TS_DIR, progress=step(60, 39)):
                    pass
            finally:
                con.close()
            self.clear_caches()
            self._marker.unlink()
            self.status, self.progress, self.message = "ok", 100, ""
            log.info("演示数据就绪")
            return True
        except Exception as e:
            log.critical("演示数据生成失败", exc_info=True)
            self.status, self.message = "error", f"演示数据生成失败：{e}"
            return False

    def start_background(self, force: bool = False) -> bool:
        """后台初始化；已在进行时返回 False。"""
        with self._mu:
            if self.status == "initializing":
                return False
            if not force and not self.needs_init():
                self.status, self.progress = "ok", 100
                return True
            self.status, self.progress, self.message = "initializing", 0, "准备中"
        if force:
            self.stop_sessions()
        threading.Thread(target=self.initialize, args=(force,), daemon=True, name="init-data").start()
        return True

    # ------------------------------------------------------------ 配置与停止
    @staticmethod
    def clear_caches() -> None:
        from ..offline.data import offline_config, ui_config
        from ..predictor.fopdt import online_config
        from . import main as M
        for f in (M._onto, offline_config, ui_config, online_config):
            f.cache_clear()

    def reset_config(self) -> dict:
        from ..ontology.versions import publish
        bak = paths.reset_config()
        self.clear_caches()
        con = store.connect()
        try:
            ver, created = publish(con, note="恢复出厂默认配置")
        finally:
            con.close()
        self.clear_caches()
        log.info("已恢复默认配置，原配置备份到 %s", bak)
        return {"backup": str(bak), "onto_version": ver, "onto_changed": created}

    @staticmethod
    def stop_sessions() -> None:
        """停模拟器；未结束的会话按“结束导航”收尾，记录写库。"""
        from . import online
        with online._mu:
            runners = list(online.SESSIONS.values())
            online.SESSIONS.clear()
        for r in runners:
            r.stop_flag = True
        for r in runners:
            try:
                r.nav.stop()
            except Exception:
                log.exception("会话 %s 收尾失败", r.nav.id)
            r.th.join(timeout=2)


RT = Runtime()
