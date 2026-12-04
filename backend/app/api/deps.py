"""FastAPI 依赖：当前用户解析与鉴权。

采用 OAuth2 密码流，tokenUrl 指向 /auth/token（表单版），
以便 Swagger 的 Authorize 按钮可直接使用；前端调用的是 /auth/login（JSON 版）。
"""

from collections.abc import Callable

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy.orm import Session

from app.core.config import settings
from app.core.security import decode_token
from app.db.session import get_db
from app.models.user import User

oauth2_scheme = OAuth2PasswordBearer(
    tokenUrl=f"{settings.api_v1_prefix}/auth/token",
    auto_error=False,
)

_CREDENTIALS_EXC = HTTPException(
    status_code=status.HTTP_401_UNAUTHORIZED,
    detail="登录状态无效或已过期，请重新登录",
    headers={"WWW-Authenticate": "Bearer"},
)


def get_current_user(
    token: str | None = Depends(oauth2_scheme),
    db: Session = Depends(get_db),
) -> User:
    """由令牌解析当前用户，令牌无效或账号停用一律 401。"""
    if not token:
        raise _CREDENTIALS_EXC
    try:
        payload = decode_token(token)
    except jwt.PyJWTError:
        raise _CREDENTIALS_EXC

    if payload.get("type") != "access":
        raise _CREDENTIALS_EXC

    user_id = payload.get("sub")
    if user_id is None:
        raise _CREDENTIALS_EXC

    user = db.get(User, int(user_id))
    if user is None or not user.is_active:
        raise _CREDENTIALS_EXC
    return user


def require_roles(*role_codes: str) -> Callable[..., User]:
    """要求用户至少具备其中一个角色。"""

    def checker(user: User = Depends(get_current_user)) -> User:
        if not user.has_any_role(*role_codes):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"需要角色：{' / '.join(role_codes)}",
            )
        return user

    return checker


def require_permission(code: str) -> Callable[..., User]:
    """要求用户具备指定权限（角色权限的并集）。"""

    def checker(user: User = Depends(get_current_user)) -> User:
        if not user.has_permission(code):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"缺少权限：{code}",
            )
        return user

    return checker
