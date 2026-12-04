"""数据库会话管理。

默认 SQLite 便于本地起步；切换 MySQL 只需改 DATABASE_URL。
Base 定义在 db/base.py，此处仅负责引擎与会话，避免循环导入。
"""

from collections.abc import Generator

from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import settings
from app.db.base import Base

# SQLite 在多线程下需要放开 check_same_thread；
# timeout 放宽到 30 秒，减少后台推理任务与请求线程争锁时的 database is locked
connect_args = (
    {"check_same_thread": False, "timeout": 30}
    if settings.database_url.startswith("sqlite")
    else {}
)

engine = create_engine(
    settings.database_url,
    echo=settings.sql_echo,
    pool_pre_ping=True,
    connect_args=connect_args,
)

SessionLocal = sessionmaker(bind=engine, autocommit=False, autoflush=False)


def get_db() -> Generator[Session, None, None]:
    """FastAPI 依赖：按请求提供会话并在结束时关闭。"""
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


__all__ = ["Base", "SessionLocal", "engine", "get_db"]
