"""审计日志与系统管理相关的出入参。"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    user_id: int | None = None
    username: str | None = None
    action: str
    target_type: str | None = None
    target_id: int | None = None
    detail: dict | None = None
    ip: str | None = None
    created_at: datetime


class AuditLogListOut(BaseModel):
    items: list[AuditLogOut]
    total: int
    page: int
    page_size: int
    pages: int


class AuditActionOut(BaseModel):
    """审计动作字典，供前端筛选下拉使用。"""

    action: str
    count: int = Field(description="该动作的记录条数")
