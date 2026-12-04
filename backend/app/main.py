"""FastAPI 应用入口。"""

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import api_router
from app.core.config import settings

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """启动时确保存储目录存在，并在非开发环境拦截占位密钥。"""
    for directory in (settings.images_dir, settings.cache_dir, settings.model_root):
        directory.mkdir(parents=True, exist_ok=True)

    if settings.is_insecure_secret:
        if settings.app_env.lower() not in ("dev", "local", "test"):
            raise RuntimeError(
                "SECRET_KEY 仍为占位值或长度不足 32 字节，"
                f"当前 APP_ENV={settings.app_env} 不允许启动，请先配置正式密钥。"
            )
        logger.warning("SECRET_KEY 使用占位值，仅限本地开发；部署前必须更换。")

    yield

    # 停掉后台推理线程池，避免进程退出时任务被硬中断
    from app.services.task_runner import task_runner

    task_runner.shutdown()


app = FastAPI(
    title="胸片病灶分析与辅助诊断系统",
    description="科研原型，仅供科研与教学使用，不作为临床诊断依据。",
    version="0.1.0",
    docs_url="/docs",
    openapi_url=f"{settings.api_v1_prefix}/openapi.json",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    # 局域网内的其他设备访问前端时来源是内网 IP，单靠 localhost 白名单不够；
    # 具体规则见 settings.cors_allow_origin_regex
    allow_origin_regex=settings.cors_allow_origin_regex,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router, prefix=settings.api_v1_prefix)


@app.get("/health", tags=["系统"])
async def health() -> dict:
    """健康检查，供前端联调与部署探针使用。"""
    return {"status": "ok", "app": settings.app_name, "env": settings.app_env}
