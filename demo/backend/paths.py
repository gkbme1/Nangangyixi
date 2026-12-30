"""目录约定（桌面化打包说明 §3.2）。

只读资源  出厂默认配置与本体、前端页面、VERSION：打包后在 exe 的 _internal 目录，开发时在仓库里。
可写数据  <data-dir>/config、ontology、data、logs：由 init(data_dir) 设定，绝不写安装目录。

不调用 init 时（开发命令、测试）沿用仓库内的 config/ 与 data/（或 DEMO_DATA_DIR）。
目录通过环境变量传给批次生成 / 回放验证的子进程，所以 init 必须先于其他 backend 模块导入。
"""
from __future__ import annotations

import os
import shutil
import sys
from datetime import datetime
from pathlib import Path

ENV = "FEEDNAV_DATA_DIR"
ROOT = Path(__file__).resolve().parents[1]
FROZEN = bool(getattr(sys, "frozen", False))
_BUNDLE = Path(getattr(sys, "_MEIPASS", ROOT))


def home() -> Path | None:
    """--data-dir；None = 开发方式，直接用仓库目录。"""
    v = os.environ.get(ENV)
    return Path(v) if v else None


def resource_dir() -> Path:
    """出厂默认配置（只读），本体在其 ontology/ 子目录。"""
    return _BUNDLE / "default-config" if FROZEN else ROOT / "config"


def config_dir() -> Path:
    h = home()
    return h / "config" if h else ROOT / "config"


def ontology_dir() -> Path:
    h = home()
    return h / "ontology" if h else ROOT / "config" / "ontology"


def data_dir() -> Path:
    h = home()
    return h / "data" if h else Path(os.environ.get("DEMO_DATA_DIR") or ROOT / "data")


def logs_dir() -> Path:
    return (home() or ROOT / "out") / "logs"


def web_dir(static_dir: str | Path | None = None) -> Path:
    if static_dir:
        return Path(static_dir).resolve()
    return _BUNDLE / "web" if FROZEN else ROOT / "frontend" / "dist"


def version() -> str:
    try:
        return (_BUNDLE / "VERSION").read_text(encoding="utf-8").strip()
    except OSError:
        return "0.0.0"


# ------------------------------------------------------------- 首次运行与恢复
def _copy_new(dst: Path, *ignore: str) -> None:
    """默认配置 → dst。先拷到临时目录再改名，中途断电不会留下半份配置。"""
    src = resource_dir() / "ontology" if dst.name == "ontology" else resource_dir()
    tmp = dst.with_name(dst.name + ".tmp")
    shutil.rmtree(tmp, ignore_errors=True)
    shutil.copytree(src, tmp, ignore=shutil.ignore_patterns(*ignore) if ignore else None)
    tmp.rename(dst)


def init(data_dir: str | Path) -> Path:
    """设定数据目录；没有 config/、ontology/ 时从出厂默认复制，已有的不覆盖。"""
    h = Path(data_dir).resolve()
    h.mkdir(parents=True, exist_ok=True)
    os.environ[ENV] = str(h)
    for d in ("data", "logs"):
        (h / d).mkdir(exist_ok=True)
    if not (h / "config").exists():
        _copy_new(h / "config", "ontology")
    if not (h / "ontology").exists():
        _copy_new(h / "ontology")
    for f in resource_dir().glob("*.yaml"):          # 升级后新增的配置文件补上，已有的不动
        if not (h / "config" / f.name).exists():
            shutil.copyfile(f, h / "config" / f.name)
    return h


def reset_config() -> Path:
    """用出厂默认覆盖 config 与 ontology，先备份到 config_backup_<时间>。
    口令（web.yaml）、局域网设置（desktop.json）与界面保存的 AI 设置（ai.local.yaml）不属于出厂配置，保留。"""
    h = home()
    if h is None:
        raise RuntimeError("开发方式直接使用仓库内的 config/，不能恢复默认配置")
    bak = h / f"config_backup_{datetime.now():%Y%m%d_%H%M%S}"
    n = 2
    while bak.exists():
        bak = bak.with_name(f"{bak.name.split('-')[0]}-{n}")
        n += 1
    for d in ("config", "ontology"):
        shutil.copytree(h / d, bak / d)
    for f in ("extract.local.yaml", "effect.local.yaml"):                # 界面改过的提取设置、效果标准也回到默认，备份里有
        (h / "config" / f).unlink(missing_ok=True)
    shutil.copytree(resource_dir(), h / "config", dirs_exist_ok=True, ignore=shutil.ignore_patterns("ontology"))
    shutil.rmtree(h / "ontology")
    _copy_new(h / "ontology")
    return bak


# --------------------------------------------------------------------- 日志
def uvicorn_log_config(level: str = "info") -> dict:
    """backend.log，10 MB × 5 个轮转；有控制台时同时输出到控制台。"""
    logs_dir().mkdir(parents=True, exist_ok=True)
    handlers: dict = {"file": {
        "class": "logging.handlers.RotatingFileHandler", "filename": str(logs_dir() / "backend.log"),
        "maxBytes": 10 * 1024 * 1024, "backupCount": 5, "encoding": "utf-8", "formatter": "f", "filters": ["redact"]}}
    if sys.stderr is not None:                      # console=False 的 exe 没有标准输出
        handlers["console"] = {"class": "logging.StreamHandler", "formatter": "f", "filters": ["redact"]}
    lv = level.upper()
    return {
        "version": 1, "disable_existing_loggers": False,
        "filters": {"redact": {"()": "backend.procs.RedactToken"}},
        "formatters": {"f": {"format": "%(asctime)s %(levelname)s %(name)s: %(message)s"}},
        "handlers": handlers,
        "root": {"level": lv, "handlers": list(handlers)},
        "loggers": {n: {"level": lv, "handlers": [], "propagate": True} for n in ("uvicorn", "uvicorn.error")},
    }
