"""ORM 基类与公共字段。

独立于 session 模块，避免模型导入时触发引擎创建。
"""

from datetime import datetime

from sqlalchemy import DateTime, func
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def now() -> datetime:
    """当前本地时间（naive）。

    统一用服务器本地时间而非 UTC：这是院内单机/内网部署，
    报告的生成时间与签发时间会打印到纸质归档件上，必须与医师看到的时钟一致。
    早期实现里 created_at 走 UTC、业务时间戳走本地，导致同一份 PDF 上
    两个时间差 8 小时，因此统一为本地时间。

    若将来需要跨时区部署，应改回 UTC 存储，并在接口序列化层统一转时区，
    同时迁移已有数据。
    """
    return datetime.now()


class Base(DeclarativeBase):
    """所有 ORM 实体的基类。"""


class TimestampMixin:
    """创建与更新时间，由数据库与服务层共同保证。"""

    created_at: Mapped[datetime] = mapped_column(
        DateTime, default=now, server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime, default=now, onupdate=now, server_default=func.now(), nullable=False
    )
