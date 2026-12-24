"""大模型调用（config/ai.yaml）。用通用的 /chat/completions 接口，不绑定某一家服务；只用标准库，打包不增依赖。"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from urllib.parse import urlparse

import yaml

from .. import paths


class LLMError(RuntimeError):
    pass


def config() -> dict:
    """每次读取，改完配置不用重启。没填全视为未开启。"""
    d = {"enabled": False, "base_url": "", "model": "", "api_key_env": "FEEDNAV_AI_KEY", "timeout_s": 60}
    try:
        d |= yaml.safe_load((paths.config_dir() / "ai.yaml").read_text(encoding="utf-8")) or {}
    except (OSError, yaml.YAMLError):
        d["enabled"] = False
    d["enabled"] = bool(d["enabled"] and d["model"] and urlparse(str(d["base_url"])).scheme in ("http", "https"))
    return d


def public() -> dict:
    c = config()
    return {"enabled": c["enabled"], "model": c["model"], "host": urlparse(c["base_url"]).netloc} if c["enabled"] else {"enabled": False}


def chat(system: str, user: str) -> str:
    c = config()
    head = {"Content-Type": "application/json"}
    key = os.environ.get(c["api_key_env"] or "")
    if key:
        head["Authorization"] = f"Bearer {key}"
    body = {"model": c["model"], "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
    req = urllib.request.Request(c["base_url"].rstrip("/") + "/chat/completions", json.dumps(body).encode(), head)
    try:
        with urllib.request.urlopen(req, timeout=float(c["timeout_s"])) as r:
            text = json.loads(r.read())["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as e:
        raise LLMError(f"服务返回 {e.code}" + ("，请检查密钥" if e.code in (401, 403) else "")) from None
    except (urllib.error.URLError, TimeoutError, OSError) as e:
        raise LLMError(f"连接不上（{getattr(e, 'reason', e)}）") from None
    except (ValueError, KeyError, IndexError, TypeError):
        raise LLMError("返回内容不是预期格式") from None
    text = re.sub(r"<think>.*?</think>", "", text or "", flags=re.S).strip()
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
