"""后端启动入口（桌面化打包说明 §3.1、§10.2）。

客户端方式   FeedNavBackend --port 18080 --data-dir <目录> --parent-pid <pid>     令牌用环境变量 FEEDNAV_TOKEN 或 --token
服务器方式   FeedNavBackend --host 0.0.0.0 --port 18080 --web --data-dir <目录>
维护命令     FeedNavBackendCli --data-dir <目录> --set-passcode | --reset-demo-data

退出码：0 正常；2 参数或配置不完整；3 初始化失败；10 端口被占用。
"""
from __future__ import annotations

import argparse
import logging
import logging.config
import multiprocessing
import os
import socket
import sys
import threading
from pathlib import Path

if not getattr(sys, "frozen", False):               # 源码方式直接运行本文件时，让 backend 包可导入
    _here = Path(__file__).resolve().parent
    sys.path[:] = [str(_here.parent)] + [p for p in sys.path if Path(p or ".").resolve() != _here]

EXIT_USAGE, EXIT_INIT, EXIT_PORT = 2, 3, 10


def parse(argv=None) -> argparse.Namespace:
    ap = argparse.ArgumentParser(description="投料导航Demo 后端")
    ap.add_argument("--port", type=int)
    ap.add_argument("--data-dir", required=True)
    ap.add_argument("--token", default=os.environ.get("FEEDNAV_TOKEN") or None)
    ap.add_argument("--parent-pid", type=int)
    ap.add_argument("--log-level", default="info", choices=["debug", "info", "warning", "error"])
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--web", action="store_true", help="开启网页访问（须先设置访问口令）")
    ap.add_argument("--static-dir", help="前端页面目录，默认用打包内的 web/")
    ap.add_argument("--set-passcode", action="store_true", help="设置访问口令后退出")
    ap.add_argument("--reset-demo-data", action="store_true", help="重置演示数据后退出（先停止服务）")
    a = ap.parse_args(argv)
    if a.port is None and not (a.set_passcode or a.reset_demo_data):
        ap.error("缺少 --port")
    return a


def bind(host: str, port: int) -> socket.socket:
    """自己绑定端口：Windows 上 uvicorn 用的 SO_REUSEADDR 会允许两个程序占同一端口，必须独占。"""
    s = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    if sys.platform == "win32":
        s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
    else:
        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        s.bind((host, port))
        s.listen(128)
    except OSError:
        s.close()
        raise
    return s


def set_passcode() -> int:
    import getpass
    from backend.api.access import MIN_PASSCODE, save_passcode
    try:
        a = getpass.getpass(f"访问口令（至少 {MIN_PASSCODE} 位，输入时不显示）：")
        b = getpass.getpass("再输一次：")
    except (EOFError, KeyboardInterrupt):
        print("已取消，未修改")
        return EXIT_USAGE
    if a != b:
        print("两次输入不一致，未修改")
        return EXIT_USAGE
    try:
        save_passcode(a)
    except ValueError as e:
        print(e)
        return EXIT_USAGE
    print("访问口令已保存（重启服务后生效）")
    return 0


def main(argv=None) -> int:
    multiprocessing.freeze_support()
    a = parse(argv)

    from backend import paths, procs
    paths.init(data_dir=a.data_dir)                  # 先定数据目录，再导入其他模块
    if a.set_passcode:
        return set_passcode()

    log_cfg = paths.uvicorn_log_config(a.log_level)
    logging.config.dictConfig(log_cfg)
    log = logging.getLogger("feednav")
    sys.excepthook = lambda t, v, tb: log.critical("未捕获异常", exc_info=(t, v, tb))
    threading.excepthook = lambda x: log.critical("线程 %s 未捕获异常", x.thread and x.thread.name,
                                                  exc_info=(x.exc_type, x.exc_value, x.exc_traceback))
    if a.parent_pid:
        procs.watch_parent(a.parent_pid)

    if a.reset_demo_data:
        from backend.api.runtime import RT
        return 0 if RT.initialize(force=True) else EXIT_INIT

    from backend.api.access import has_passcode
    host, web = a.host, a.web
    if web and not has_passcode():
        log.warning("未设置访问口令，--web 不生效（先用 --set-passcode 设置）")
        web = False
    if not web and host != "127.0.0.1":
        log.warning("网页访问未开启，只监听 127.0.0.1（忽略 --host %s）", host)
        host = "127.0.0.1"
    if not web and not a.token:
        log.error("既没有内部令牌，也没有开启网页访问，服务无人可用，退出")
        return EXIT_USAGE

    try:
        sock = bind(host, a.port)
    except OSError as e:
        log.error("端口 %s 不可用：%s", a.port, e)
        return EXIT_PORT

    import uvicorn
    from backend.api.app import create_app
    from backend.api.runtime import RT
    try:
        app = create_app(token=a.token, web=web, static_dir=a.static_dir)
        server = uvicorn.Server(uvicorn.Config(app, log_config=log_cfg, access_log=False, server_header=False,
                                               proxy_headers=False, timeout_graceful_shutdown=2))
        RT.on_shutdown = lambda: setattr(server, "should_exit", True)
        RT.start_background()
        log.info("版本 %s，监听 %s:%s，网页访问%s，数据目录 %s", paths.version(), host, a.port,
                 "开启" if web else "关闭", paths.home())
        server.run(sockets=[sock])
        RT.stop_sessions()
        log.info("已退出")
    except Exception:
        log.critical("启动失败", exc_info=True)
        return EXIT_INIT
    return 0


if __name__ == "__main__":
    code = main()
    logging.shutdown()
    from backend.procs import exit_now
    exit_now(code)                                   # 不等后台线程，并清掉仍在跑的子进程
