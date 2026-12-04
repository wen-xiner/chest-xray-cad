"""ORM 实体到输出模型的转换。

集中放置，避免各路由重复拼装；
permissions 是 ORM 上的计算属性，无法由 from_attributes 自动填充，故在此显式赋值。
"""

from app.models.user import User
from app.schemas.user import RoleOut, UserOut


def user_to_out(user: User) -> UserOut:
    return UserOut(
        id=user.id,
        username=user.username,
        real_name=user.real_name,
        employee_no=user.employee_no,
        title=user.title,
        department=user.department,
        is_active=user.is_active,
        last_login_at=user.last_login_at,
        roles=[RoleOut.model_validate(r) for r in user.roles],
        permissions=sorted(user.permission_codes),
    )
