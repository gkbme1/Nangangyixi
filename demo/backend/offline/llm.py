"""大模型调用。用通用的 /chat/completions 接口，不绑定某一家服务；只用标准库，打包不增依赖。

设置来自界面“AI 设置”（ai.local.yaml），没有在界面保存过时用 config/ai.yaml。每次调用都重新读取，改完即生效。
密钥在 Windows 上用系统的数据保护（DPAPI，绑定当前 Windows 用户）加密后保存，任何接口都不返回它。
"""
from __future__ import annotations

import base64
import http.client
import ipaddress
import json
import os
import re
import sys
import urllib.error
import urllib.request
from pathlib import Path
from urllib.parse import urlsplit

import yaml

from .. import paths

DEFAULTS = {"enabled": False, "base_url": "", "model": "", "api_key_env": "FEEDNAV_AI_KEY", "timeout_s": 60, "share_stats": False, "share_stage": False}
TIMEOUT = (5, 300)


class LLMError(RuntimeError):
    pass


# ------------------------------------------------------------------ 设置
def _local() -> Path:
    """界面保存的设置。开发方式放数据目录：仓库的 config/ 会被提交和打进安装包。"""
    return (paths.config_dir() if paths.home() else paths.data_dir()) / "ai.local.yaml"


def _read(p: Path) -> dict:
    try:
        d = yaml.safe_load(p.read_text(encoding="utf-8"))
    except (OSError, ValueError, yaml.YAMLError):
        return {}
    return {k: v for k, v in d.items() if v is not None} if isinstance(d, dict) else {}


def _origin(url) -> str:
    try:
        u = urlsplit(str(url))
        return f"{u.scheme}://{u.hostname}:{u.port or (443 if u.scheme == 'https' else 80)}" if u.hostname else ""
    except ValueError:
        return ""


def _dpapi(data: bytes, protect: bool) -> bytes:
    import ctypes
    from ctypes import wintypes

    class Blob(ctypes.Structure):
        _fields_ = [("cb", wintypes.DWORD), ("p", ctypes.POINTER(ctypes.c_char))]

    crypt = ctypes.WinDLL("crypt32", use_last_error=True)
    free = ctypes.WinDLL("kernel32").LocalFree
    free.argtypes, free.restype = [ctypes.c_void_p], ctypes.c_void_p
    f = crypt.CryptProtectData if protect else crypt.CryptUnprotectData
    f.argtypes = [ctypes.POINTER(Blob), *[ctypes.c_void_p] * 4, wintypes.DWORD, ctypes.POINTER(Blob)]
    f.restype = wintypes.BOOL
    buf = ctypes.create_string_buffer(data, len(data))
    src, out = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_char))), Blob()
    if not f(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(out)):      # 1 = 不弹系统界面
        raise OSError(ctypes.get_last_error(), "DPAPI")
    try:
        return ctypes.string_at(out.p, out.cb)
    finally:
        free(ctypes.cast(out.p, ctypes.c_void_p))


def _seal(key: str) -> dict:
    if sys.platform != "win32":
        return {"plain": key}                       # 文件只有本用户可读
    try:
        return {"dpapi": base64.b64encode(_dpapi(key.encode(), True)).decode()}
    except OSError as e:
        raise ValueError(f"系统加密密钥失败（{e.errno}），密钥没有保存；可改用环境变量提供密钥") from None


def _unseal(d) -> str | None:
    """None = 存过但读不出来（例如换了 Windows 用户）。"""
    try:
        return _dpapi(base64.b64decode(d["dpapi"]), False).decode() if "dpapi" in d else str(d["plain"])
    except (OSError, AttributeError, KeyError, TypeError, ValueError):
        return None


def settings() -> dict:
    """合并后的设置，key_state：saved 界面保存 / env 环境变量 / unreadable 读不出来 / none。"""
    d = DEFAULTS | _read(paths.config_dir() / "ai.yaml") | _read(_local())
    box = d.pop("key", None)
    env = os.environ.get(str(d["api_key_env"]))
    if box:
        d["key"] = _unseal(box) if d.get("key_for") == _origin(d["base_url"]) else None
        d["key_state"] = "saved" if d["key"] else "unreadable"
    else:
        d["key"], d["key_state"] = env, "env" if env else "none"
    try:
        d["timeout_s"] = min(max(float(d["timeout_s"]), 1), TIMEOUT[1])
    except (TypeError, ValueError):
        d["timeout_s"] = DEFAULTS["timeout_s"]
    return d


def config() -> dict:
    """实际使用的设置：地址或模型没填全视为未开启。"""
    d = settings()
    d["share_stats"], d["share_stage"] = d["share_stats"] is True, d["share_stage"] is True
    d["enabled"] = bool(d["enabled"] is True and d["model"] and _origin(d["base_url"]).startswith(("http://", "https://")))
    return d


def public() -> dict:
    c = config()
    return {"enabled": True, "model": c["model"], "host": urlsplit(c["base_url"]).netloc, "share_stats": c["share_stats"], "share_stage": c["share_stage"]} if c["enabled"] else {"enabled": False}


def admin_view() -> dict:
    s = settings()
    return {k: s[k] for k in ("enabled", "base_url", "model", "timeout_s", "share_stats", "share_stage", "key_state", "api_key_env")}


def merge(enabled: bool, base_url: str, model: str, timeout_s: float, key: str | None, share_stats: bool = False, share_stage: bool = False) -> dict:
    """校验界面提交的设置。key：None 沿用原来的，空串清除。换了服务地址不沿用，免得密钥发给别的服务。"""
    url = re.sub(r"/+(chat/completions/*)?$", "", base_url.strip())
    model = model.strip()
    if url:
        try:
            u = urlsplit(url)
            ok = u.scheme in ("http", "https") and u.hostname and not (u.username or u.password or u.query or u.fragment) and (u.port or 1) \
                and url.isascii() and not re.search(r"\s", url)
        except ValueError:
            ok = False
        if not ok:
            raise ValueError("服务地址不对，应类似 http://10.0.0.8:8000/v1")
    if enabled and not (url and model):
        raise ValueError("开启 AI 前要填写服务地址和模型名")
    if not TIMEOUT[0] <= timeout_s <= TIMEOUT[1]:
        raise ValueError(f"超时应在 {TIMEOUT[0]}～{TIMEOUT[1]} 秒之间")
    if key is not None:
        key = key.strip()
        if not re.fullmatch(r"[!-~]*", key):
            raise ValueError("密钥里有空格或非英文字符，请重新复制")
    old = settings()
    c = {"enabled": enabled, "base_url": url, "model": model, "timeout_s": timeout_s, "share_stats": share_stats, "share_stage": share_stage}
    same = _origin(url) == _origin(old["base_url"])
    c["api_key_env"] = old["api_key_env"] if same or not old["base_url"] else ""       # 换了服务也不再取环境变量
    if key:
        return {**c, "key": key, "key_state": "saved"}
    if key is None and old["key_state"] in ("saved", "unreadable") and same:
        return {**c, "key": old["key"], "key_state": old["key_state"]}
    env = os.environ.get(str(c["api_key_env"]))
    return {**c, "key": env, "key_state": "env" if env else "none"}


def save(c: dict) -> None:
    p = _local()
    d = {k: c[k] for k in ("enabled", "base_url", "model", "timeout_s", "share_stats", "share_stage", "api_key_env")}
    if c["key_state"] == "saved":
        d |= {"key": _seal(c["key"]), "key_for": _origin(c["base_url"])}
    elif c["key_state"] == "unreadable":            # 换回原来的 Windows 用户还能用
        old = _read(p)
        d |= {k: old[k] for k in ("key", "key_for") if k in old}
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.unlink(missing_ok=True)
    with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
        yaml.safe_dump(d, f, allow_unicode=True, sort_keys=False)
    os.replace(tmp, p)


# ------------------------------------------------------------------ 调用
class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """不跟随跳转：密钥和操作数据只发给填写的地址。"""
    def redirect_request(self, *a):
        return None


def _is_loopback(url: str) -> bool:
    """地址是不是本机（localhost 或回环 IP）。"""
    host = urlsplit(url).hostname or ""
    try:
        return host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:                              # 普通域名
        return False


def chat(system: str, user: str, c: dict | None = None) -> str:
    c = c or config()
    head = {"Content-Type": "application/json"}
    if c["key"]:
        head["Authorization"] = f"Bearer {c['key']}"
    body = {"model": c["model"], "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    try:
        req = urllib.request.Request(c["base_url"].rstrip("/") + "/chat/completions", json.dumps(body).encode(), head)
        direct = [urllib.request.ProxyHandler({})] if _is_loopback(c["base_url"]) else []      # 本机服务直连，不走系统代理
        with urllib.request.build_opener(_NoRedirect, *direct).open(req, timeout=c["timeout_s"]) as r:
            raw = r.read()
    except urllib.error.HTTPError as e:
        hint = {401: "，请检查密钥", 403: "，请检查密钥", 404: "，请检查服务地址和模型名"}.get(e.code, "，地址发生跳转，请填写最终地址" if 300 <= e.code < 400 else "")
        raise LLMError(f"服务返回 {e.code}{hint}") from None
    except (http.client.HTTPException, OSError, ValueError) as e:
        why = getattr(e, "reason", e)
        raise LLMError("等待超时" if isinstance(why, TimeoutError) else f"连接不上（{type(why).__name__ if isinstance(e, ValueError) else why}）") from None
    try:
        text = json.loads(raw)["choices"][0]["message"]["content"]
        text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
    except (ValueError, KeyError, IndexError, TypeError):
        raise LLMError("返回内容不是预期格式") from None
    if not text:
        raise LLMError("返回内容为空")
    return text


def parse_json(text: str) -> dict:
    m = re.search(r"\{.*\}", text, re.S)
    try:
        d = json.loads(m.group(0)) if m else None
    except ValueError:
        d = None
    if not isinstance(d, dict):
        raise LLMError("返回的规则不是 JSON")
    return d
