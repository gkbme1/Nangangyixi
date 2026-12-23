"""组装 FastAPI 应用：业务接口 + 身份校验 + （可选）前端页面。"""
from __future__ import annotations

import mimetypes

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles

from .. import paths
from .access import Access, AccessMiddleware, build_router
from .runtime import RT

ORIGINS = ["app://feednav", "http://localhost:5173", "http://127.0.0.1:5173"]


def create_app(token: str | None = None, web: bool = False, static_dir=None, open_access: bool = False) -> FastAPI:
    from . import main
    app = FastAPI(title="裂解炉投料导航 Demo", version=paths.version(),
                  **({} if open_access else {"docs_url": None, "redoc_url": None, "openapi_url": None}))
    access = Access(token, web, open_access)
    app.state.access = access
    app.add_middleware(AccessMiddleware, access=access, runtime=RT)
    app.add_middleware(CORSMiddleware, allow_origins=ORIGINS, allow_methods=["*"],      # 后加的在外层：预检不需令牌
                       allow_headers=["Content-Type", "X-FeedNav-Token"])
    app.include_router(build_router(access, RT))
    app.include_router(main.router)
    if web or open_access:
        # Windows 注册表可能把 .js 映射成 text/plain，浏览器会拒绝执行模块脚本（页面空白）
        mimetypes.add_type("text/javascript", ".js")
        mimetypes.add_type("text/css", ".css")
        d = paths.web_dir(static_dir)
        if (d / "index.html").exists():
            app.mount("/", StaticFiles(directory=d, html=True), name="web")
        elif web:
            raise RuntimeError(f"找不到前端页面：{d}")
    return app
