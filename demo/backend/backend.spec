# -*- mode: python ; coding: utf-8 -*-
# 后端打包（桌面化打包说明 §4、§10.7）。在 Windows x64 上执行：pyinstaller backend.spec --noconfirm --clean
#   FeedNavBackend     服务进程，无控制台窗口
#   FeedNavBackendCli  同一程序的控制台版：设置口令、重置演示数据、排查启动报错
from pathlib import Path
from PyInstaller.utils.hooks import collect_submodules

root = Path(SPECPATH).parent
hidden = (
    collect_submodules("uvicorn")
    + collect_submodules("websockets")
    + ["pyarrow.vendored.version", "networkx", "logging.handlers"]
)

a = Analysis(
    ["run_server.py"],
    pathex=[str(root)],
    hiddenimports=hidden,
    datas=[
        (str(root / "config"), "default-config"),
        (str(root / "frontend" / "dist"), "web"),
        (str(root / "VERSION"), "."),
    ],
    excludes=["tkinter", "matplotlib", "IPython", "pytest", "PIL"],
)
pyz = PYZ(a.pure)


def exe(name, console):
    return EXE(pyz, a.scripts, [], exclude_binaries=True, name=name, console=console, upx=False)


coll = COLLECT(exe("FeedNavBackend", False), exe("FeedNavBackendCli", True), a.binaries, a.datas, name="backend", upx=False)
