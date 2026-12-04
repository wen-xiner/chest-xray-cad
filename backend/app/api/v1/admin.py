"""系统管理接口：审计日志查看。

方案第六节系统与模型管理模块的一部分。审计日志记录操作人、操作类型、
操作对象与时间，用于问题追查，因此提供按人、按动作、按对象、按时间段的检索。

日志只读，不提供修改与删除接口——审计记录能被改就失去意义了。
"""

from __future__ import annotations

from datetime import datetime, timedelta

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.db.session import get_db
from app.models.audit import AuditLog
from app.models.user import User
from app.schemas.audit import AuditActionOut, AuditLogListOut, AuditLogOut

router = APIRouter(prefix="/audit-logs", tags=["系统管理"])


@router.get("", response_model=AuditLogListOut, summary="审计日志列表")
def list_audit_logs(
    action: str | None = Query(default=None, description="操作类型，如 login / user_create"),
    username: str | None = Query(default=None, description="操作人，模糊匹配"),
    target_type: str | None = Query(default=None, description="对象类型，如 image / report"),
    target_id: int | None = Query(default=None),
    days: int | None = Query(default=None, ge=1, le=365, description="仅看最近 N 天"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=50, ge=1, le=200),
    user: User = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
) -> AuditLogListOut:
    stmt = select(AuditLog)
    count_stmt = select(func.count(AuditLog.id))

    conditions = []
    if action:
        conditions.append(AuditLog.action == action)
    if username:
        conditions.append(AuditLog.username.like(f"%{username}%"))
    if target_type:
        conditions.append(AuditLog.target_type == target_type)
    if target_id is not None:
        conditions.append(AuditLog.target_id == target_id)
    if days:
        conditions.append(AuditLog.created_at >= datetime.now() - timedelta(days=days))

    for cond in conditions:
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = db.scalar(count_stmt) or 0
    rows = db.scalars(
        stmt.order_by(AuditLog.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).all()

    pages = (total + page_size - 1) // page_size if total else 0
    return AuditLogListOut(
        items=[AuditLogOut.model_validate(row) for row in rows],
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


@router.get("/actions", response_model=list[AuditActionOut], summary="出现过的操作类型统计")
def list_actions(
    user: User = Depends(require_permission("audit:read")),
    db: Session = Depends(get_db),
) -> list[AuditActionOut]:
    rows = db.execute(
        select(AuditLog.action, func.count(AuditLog.id).label("count"))
        .group_by(AuditLog.action)
        .order_by(func.count(AuditLog.id).desc())
    ).all()
    return [AuditActionOut(action=action, count=count) for action, count in rows]
