"""用户与权限管理接口。

方案第六节的用户与权限模块：账号新增、角色分配、停用、口令重置，
以及角色与权限清单查询（前端做授权配置时要展示可选角色）。

安全约束：
- 密码只写不读，重置即覆盖
- 不能停用自己，避免把唯一在用的管理员锁在门外
- 不能停用最后一个启用中的管理员
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session, selectinload

from app.api.deps import get_current_user, require_permission
from app.core.security import hash_password
from app.db.session import get_db
from app.models.audit import AuditLog
from app.models.user import Permission, Role, User
from app.schemas.converters import user_to_out
from app.schemas.user import (
    PasswordResetRequest,
    RoleWithPermissionsOut,
    UserCreate,
    UserListOut,
    UserOut,
    UserStatusUpdate,
    UserUpdate,
)

router = APIRouter(prefix="/users", tags=["用户管理"])

ADMIN_ROLE_CODE = "admin"


def _audit(db: Session, operator: User, action: str, target: User, detail: dict | None = None) -> None:
    db.add(
        AuditLog(
            user_id=operator.id,
            username=operator.username,
            action=action,
            target_type="user",
            target_id=target.id,
            detail=detail,
        )
    )


def _resolve_roles(db: Session, codes: list[str]) -> list[Role]:
    """把角色 code 列表解析成实体，任一 code 不存在即报错。

    不做"忽略未知 code"的宽容处理：静默忽略会让管理员以为授权成功，
    实际用户拿不到预期权限。
    """
    codes = list(dict.fromkeys(codes))
    if not codes:
        return []
    roles = db.scalars(select(Role).where(Role.code.in_(codes))).all()
    found = {role.code for role in roles}
    missing = [code for code in codes if code not in found]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail=f"角色不存在：{missing}"
        )
    return list(roles)


def _load_user(db: Session, user_id: int) -> User:
    user = db.scalar(
        select(User).options(selectinload(User.roles)).where(User.id == user_id)
    )
    if user is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="用户不存在")
    return user


def _active_admin_count(db: Session) -> int:
    return db.scalar(
        select(func.count(User.id))
        .join(User.roles)
        .where(Role.code == ADMIN_ROLE_CODE, User.is_active.is_(True))
    ) or 0


# ---------------------------------------------------------------- 角色与权限


@router.get("/roles", response_model=list[RoleWithPermissionsOut], summary="角色列表（含权限）")
def list_roles(
    user: User = Depends(require_permission("user:read")),
    db: Session = Depends(get_db),
) -> list[RoleWithPermissionsOut]:
    roles = db.scalars(select(Role).options(selectinload(Role.permissions)).order_by(Role.id)).unique().all()
    return [
        RoleWithPermissionsOut(
            id=role.id,
            code=role.code,
            name=role.name,
            description=role.description,
            permissions=sorted(p.code for p in role.permissions),
        )
        for role in roles
    ]


@router.get("/permissions", summary="权限清单（按模块分组）")
def list_permissions(
    user: User = Depends(require_permission("user:read")),
    db: Session = Depends(get_db),
) -> dict[str, list[dict]]:
    rows = db.scalars(select(Permission).order_by(Permission.module, Permission.code)).all()
    grouped: dict[str, list[dict]] = {}
    for item in rows:
        grouped.setdefault(item.module, []).append({"code": item.code, "name": item.name})
    return grouped


# ---------------------------------------------------------------- 用户


@router.get("", response_model=UserListOut, summary="用户列表")
def list_users(
    keyword: str | None = Query(default=None, description="匹配用户名、姓名或工号"),
    role_code: str | None = Query(default=None, description="按角色筛选"),
    is_active: bool | None = Query(default=None),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: User = Depends(require_permission("user:read")),
    db: Session = Depends(get_db),
) -> UserListOut:
    stmt = select(User).options(selectinload(User.roles))
    count_stmt = select(func.count(func.distinct(User.id)))

    conditions = []
    if keyword:
        pattern = f"%{keyword}%"
        conditions.append(
            User.username.like(pattern)
            | User.real_name.like(pattern)
            | User.employee_no.like(pattern)
        )
    if is_active is not None:
        conditions.append(User.is_active.is_(is_active))
    if role_code:
        # 角色筛选走子查询，避免与分页的 distinct 计数互相干扰
        sub = select(User.id).join(User.roles).where(Role.code == role_code)
        conditions.append(User.id.in_(sub))

    for cond in conditions:
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = db.scalar(count_stmt) or 0
    rows = db.scalars(
        stmt.order_by(User.id).offset((page - 1) * page_size).limit(page_size)
    ).unique().all()

    pages = (total + page_size - 1) // page_size if total else 0
    return UserListOut(
        items=[user_to_out(item) for item in rows],
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


@router.post("", response_model=UserOut, status_code=status.HTTP_201_CREATED, summary="新增用户")
def create_user(
    payload: UserCreate,
    operator: User = Depends(require_permission("user:create")),
    db: Session = Depends(get_db),
) -> UserOut:
    if db.scalar(select(User).where(User.username == payload.username)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"用户名已存在：{payload.username}"
        )

    roles = _resolve_roles(db, payload.role_codes)

    user = User(
        username=payload.username,
        password_hash=hash_password(payload.password),
        real_name=payload.real_name,
        employee_no=payload.employee_no,
        title=payload.title,
        department=payload.department,
        is_active=True,
    )
    user.roles = roles
    db.add(user)
    db.flush()
    _audit(db, operator, "user_create", user, {"username": user.username, "roles": payload.role_codes})
    db.commit()
    db.refresh(user)
    return user_to_out(user)


@router.get("/{user_id}", response_model=UserOut, summary="用户详情")
def get_user(
    user_id: int,
    user: User = Depends(require_permission("user:read")),
    db: Session = Depends(get_db),
) -> UserOut:
    return user_to_out(_load_user(db, user_id))


@router.put("/{user_id}", response_model=UserOut, summary="修改用户信息与角色")
def update_user(
    user_id: int,
    payload: UserUpdate,
    operator: User = Depends(require_permission("user:update")),
    db: Session = Depends(get_db),
) -> UserOut:
    target = _load_user(db, user_id)

    # 不允许改用户名：它是登录标识，改了等于换人，历史审计也对不上
    for field in ("real_name", "employee_no", "title", "department"):
        value = getattr(payload, field)
        if value is not None:
            setattr(target, field, value)

    if payload.role_codes is not None:
        new_roles = _resolve_roles(db, payload.role_codes)
        # 防止把最后一个管理员降权，导致系统再没人能进管理功能
        losing_admin = (
            target.has_any_role(ADMIN_ROLE_CODE)
            and ADMIN_ROLE_CODE not in {role.code for role in new_roles}
            and target.is_active
            and _active_admin_count(db) <= 1
        )
        if losing_admin:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="不能移除最后一个启用中管理员的 admin 角色",
            )
        target.roles = new_roles

    _audit(db, operator, "user_update", target, {"roles": payload.role_codes})
    db.commit()
    db.refresh(target)
    return user_to_out(target)


@router.patch("/{user_id}/status", response_model=UserOut, summary="启用或停用账号")
def update_user_status(
    user_id: int,
    payload: UserStatusUpdate,
    operator: User = Depends(require_permission("user:disable")),
    db: Session = Depends(get_db),
) -> UserOut:
    target = _load_user(db, user_id)

    if not payload.is_active:
        if target.id == operator.id:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="不能停用当前登录的账号"
            )
        if target.has_any_role(ADMIN_ROLE_CODE) and _active_admin_count(db) <= 1:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="不能停用最后一个启用中的管理员",
            )

    target.is_active = payload.is_active
    _audit(
        db,
        operator,
        "user_enable" if payload.is_active else "user_disable",
        target,
        {"is_active": payload.is_active},
    )
    db.commit()
    db.refresh(target)
    return user_to_out(target)


@router.post("/{user_id}/reset-password", summary="重置用户密码")
def reset_password(
    user_id: int,
    payload: PasswordResetRequest,
    operator: User = Depends(require_permission("user:update")),
    db: Session = Depends(get_db),
) -> dict:
    target = _load_user(db, user_id)
    target.password_hash = hash_password(payload.new_password)
    _audit(db, operator, "user_reset_password", target)
    db.commit()
    return {"message": f"已重置 {target.username} 的密码", "user_id": target.id}


@router.get("/{user_id}/logs", summary="该用户的操作记录")
def user_logs(
    user_id: int,
    limit: int = Query(default=50, ge=1, le=200),
    user: User = Depends(require_permission("user:read")),
    db: Session = Depends(get_db),
) -> list[dict]:
    target = _load_user(db, user_id)
    rows = db.scalars(
        select(AuditLog)
        .where(AuditLog.user_id == target.id)
        .order_by(AuditLog.id.desc())
        .limit(limit)
    ).all()
    return [
        {
            "id": item.id,
            "action": item.action,
            "target_type": item.target_type,
            "target_id": item.target_id,
            "detail": item.detail,
            "created_at": item.created_at.isoformat() if item.created_at else None,
        }
        for item in rows
    ]
