"""用户与角色的出入参。"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class RoleOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    code: str
    name: str
    description: str | None = None


class RoleWithPermissionsOut(RoleOut):
    permissions: list[str] = Field(default_factory=list, description="该角色拥有的权限码")


class UserOut(BaseModel):
    """对外暴露的用户信息，不含任何密码字段。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    username: str
    real_name: str
    employee_no: str | None = None
    title: str | None = None
    department: str | None = None
    is_active: bool
    last_login_at: datetime | None = None
    roles: list[RoleOut] = Field(default_factory=list)
    permissions: list[str] = Field(default_factory=list, description="角色权限并集")


class UserListOut(BaseModel):
    items: list[UserOut]
    total: int
    page: int
    page_size: int
    pages: int


class UserCreate(BaseModel):
    username: str = Field(min_length=3, max_length=64)
    password: str = Field(min_length=8, max_length=128)
    real_name: str = Field(min_length=1, max_length=64)
    employee_no: str | None = Field(default=None, max_length=32)
    title: str | None = Field(default=None, max_length=32)
    department: str | None = Field(default=None, max_length=64)
    role_codes: list[str] = Field(default_factory=list, description="角色 code 列表")


class UserUpdate(BaseModel):
    real_name: str | None = Field(default=None, max_length=64)
    employee_no: str | None = Field(default=None, max_length=32)
    title: str | None = Field(default=None, max_length=32)
    department: str | None = Field(default=None, max_length=64)
    role_codes: list[str] | None = None


class UserStatusUpdate(BaseModel):
    is_active: bool


class PasswordResetRequest(BaseModel):
    """管理员重置他人口令。

    只设新值，不提供"查看原密码"——密码以 PBKDF2 派生值存储，不可逆。
    """

    new_password: str = Field(min_length=8, max_length=128)
