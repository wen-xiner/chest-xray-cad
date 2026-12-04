"""认证接口：登录、当前用户、修改密码。

提供两个登录端点：
- POST /auth/login   JSON 入参，供前端调用
- POST /auth/token   表单入参，仅为了让 Swagger 的 Authorize 按钮可用
"""

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.core.config import settings
from app.core.security import (
    create_access_token,
    hash_password,
    needs_rehash,
    verify_password,
)
from app.db.base import now
from app.db.session import get_db
from app.models.audit import AuditLog
from app.models.user import User
from app.schemas.auth import ChangePasswordRequest, LoginRequest, TokenResponse
from app.schemas.converters import user_to_out
from app.schemas.user import UserOut

router = APIRouter(prefix="/auth", tags=["认证"])


def _authenticate(db: Session, username: str, password: str) -> User:
    """校验账号密码。

    账号不存在与密码错误返回同一提示，避免通过响应差异枚举用户名。
    """
    user = db.scalar(select(User).where(User.username == username))
    if user is None or not verify_password(password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="用户名或密码错误",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not user.is_active:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="账号已停用，请联系系统管理员",
        )

    # 密码已确认正确，此时才能用明文重算，顺带把旧强度的哈希升级到当前强度
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)

    return user


def _issue_token(db: Session, user: User, request: Request) -> TokenResponse:
    """签发令牌并记录登录时间与审计日志。"""
    user.last_login_at = now()
    db.add(
        AuditLog(
            user_id=user.id,
            username=user.username,
            action="login",
            target_type="user",
            target_id=user.id,
            ip=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
        )
    )
    db.commit()

    token = create_access_token(user.id, {"username": user.username})
    return TokenResponse(
        access_token=token,
        expires_in=settings.access_token_expire_minutes * 60,
        user=user_to_out(user),
    )


@router.post("/login", response_model=TokenResponse, summary="登录（JSON）")
def login_json(payload: LoginRequest, request: Request, db: Session = Depends(get_db)) -> TokenResponse:
    user = _authenticate(db, payload.username, payload.password)
    return _issue_token(db, user, request)


@router.post("/token", response_model=TokenResponse, summary="登录（表单，供 Swagger 使用）")
def login_form(
    request: Request,
    form: OAuth2PasswordRequestForm = Depends(),
    db: Session = Depends(get_db),
) -> TokenResponse:
    user = _authenticate(db, form.username, form.password)
    return _issue_token(db, user, request)


@router.get("/me", response_model=UserOut, summary="当前登录用户")
def read_me(user: User = Depends(get_current_user)) -> UserOut:
    return user_to_out(user)


@router.post("/change-password", summary="修改本账号密码")
def change_password(
    payload: ChangePasswordRequest,
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    if not verify_password(payload.old_password, user.password_hash):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="原密码不正确"
        )
    if payload.old_password == payload.new_password:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST, detail="新密码不能与原密码相同"
        )

    db_user = db.get(User, user.id)
    db_user.password_hash = hash_password(payload.new_password)
    db.add(
        AuditLog(
            user_id=db_user.id,
            username=db_user.username,
            action="change_password",
            target_type="user",
            target_id=db_user.id,
        )
    )
    db.commit()
    return {"message": "密码已更新，请使用新密码重新登录"}
