"""数据库初始化：建表 + 种子数据。

用法：
    python -m app.db.init_db

幂等：已存在的权限、角色、账号不会被重复创建，可反复执行。
默认管理员账号与初始密码通过环境变量覆盖，部署时务必修改。
"""

import os

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.labels import LABEL_CODES
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import SessionLocal, engine
from app.models import (  # noqa: F401 导入以注册全部实体
    InferenceThreshold,
    ModelVersion,
    Permission,
    Role,
    User,
)

# ---- 权限清单：模块 -> [(code, name)] ----
PERMISSIONS: dict[str, list[tuple[str, str]]] = {
    "user": [
        ("user:read", "查看用户"),
        ("user:create", "新增用户"),
        ("user:update", "修改用户"),
        ("user:disable", "停用/启用账号"),
    ],
    "image": [
        ("image:upload", "上传影像"),
        ("image:read", "查看影像"),
        ("image:delete", "删除影像"),
        ("image:verify", "影像质量初检"),
    ],
    "analysis": [
        ("analysis:create", "发起推理"),
        ("analysis:read", "查看分析结果"),
    ],
    "report": [
        ("report:read", "查看报告"),
        ("report:create", "新建报告"),
        ("report:edit", "编辑报告"),
        ("report:submit", "提交审核"),
        ("report:review", "审核报告"),
        ("report:sign", "签发报告"),
        ("report:export", "导出报告"),
    ],
    "model": [
        ("model:read", "查看模型版本"),
        ("model:manage", "管理模型版本"),
        # 阈值挂在模型版本下，code 前缀与 module 保持一致，
        # 否则前端按 code 前缀分组会多出一个 "threshold" 分组
        ("model:threshold", "配置推理阈值"),
    ],
    "audit": [
        ("audit:read", "查看审计日志"),
    ],
}

# ---- 角色定义：code -> (name, description, 权限 code 列表) ----
ROLES: dict[str, tuple[str, str, list[str]]] = {
    "technician": (
        "影像技师",
        "摄片完成后导入影像，做拍摄质量初检",
        ["image:upload", "image:read", "image:verify", "analysis:read"],
    ),
    "radiologist": (
        "诊断医师",
        "选取病例、发起智能分析、撰写诊断报告",
        [
            "image:read",
            "analysis:create",
            "analysis:read",
            "report:read",
            "report:create",
            "report:edit",
            "report:submit",
            "report:export",
            "model:read",
        ],
    ),
    "auditor": (
        "审核医师",
        "审核报告，通过签发或驳回退回",
        [
            "image:read",
            "analysis:read",
            "report:read",
            "report:review",
            "report:sign",
            "report:export",
            "model:read",
        ],
    ),
    "admin": (
        "系统管理员",
        "账号与权限维护、模型版本启用与回退、阈值配置、审计查看",
        [
            code
            for items in PERMISSIONS.values()
            for code, _ in items
        ],
    ),
}


def _seed_permissions(db: Session) -> dict[str, Permission]:
    existing = {p.code: p for p in db.scalars(select(Permission)).all()}
    for module, items in PERMISSIONS.items():
        for code, name in items:
            if code not in existing:
                perm = Permission(code=code, name=name, module=module)
                db.add(perm)
                existing[code] = perm
    db.flush()
    return existing


def _seed_roles(db: Session, perms: dict[str, Permission]) -> dict[str, Role]:
    existing = {r.code: r for r in db.scalars(select(Role)).all()}
    for code, (name, desc, perm_codes) in ROLES.items():
        role = existing.get(code)
        if role is None:
            role = Role(code=code, name=name, description=desc)
            db.add(role)
            existing[code] = role
        role.permissions = [perms[c] for c in perm_codes if c in perms]
    db.flush()
    return existing


def _seed_admin(db: Session, roles: dict[str, Role]) -> None:
    username = os.getenv("INITIAL_ADMIN_USERNAME", "admin")
    password = os.getenv("INITIAL_ADMIN_PASSWORD", "Admin@12345")

    if db.scalar(select(User).where(User.username == username)):
        return

    admin = User(
        username=username,
        password_hash=hash_password(password),
        real_name=os.getenv("INITIAL_ADMIN_REALNAME", "系统管理员"),
        title="管理员",
        is_active=True,
    )
    admin.roles = [roles["admin"]]
    db.add(admin)


def _seed_mock_model(db: Session) -> None:
    """占位模型版本。

    真实模型尚未训练，先登记一个 mock 版本让分析链路可跑通。
    file_path 留空即表示走假模型，权重就位后新建正式版本并启用，
    无需改动业务代码。
    """
    from app.services.inference import MockEngine

    name = MockEngine.name
    if db.scalar(select(ModelVersion).where(ModelVersion.name == name)):
        return

    version = ModelVersion(
        name=name,
        version=MockEngine.version,
        file_path="",
        framework="mock",
        input_size=MockEngine.input_size,
        train_data_desc="占位版本，未训练",
        is_active=True,
        description="链路联调用假模型：输出与输入相关且可复现，但没有任何医学意义，"
        "不得用于真实判断。真实模型导出 ONNX 后应新建版本并切换。",
    )
    db.add(version)
    db.flush()

    for code in LABEL_CODES:
        db.add(
            InferenceThreshold(
                model_version_id=version.id,
                label_code=code,
                threshold=0.5,
            )
        )


def init_db() -> None:
    Base.metadata.create_all(bind=engine)
    with SessionLocal() as db:
        perms = _seed_permissions(db)
        roles = _seed_roles(db, perms)
        _seed_admin(db, roles)
        _seed_mock_model(db)
        db.commit()

    print(
        f"数据库初始化完成：{len(PERMISSIONS)} 个模块 / "
        f"{sum(len(v) for v in PERMISSIONS.values())} 项权限 / "
        f"{len(ROLES)} 个角色 / {len(LABEL_CODES)} 个病理标签"
    )
    print("默认管理员：admin（账号密码可用环境变量 INITIAL_ADMIN_* 覆盖）")
    print("已登记 mock 模型版本，推理链路可跑通但结果无医学意义。")
    print("首次登录后请立即修改密码。")


if __name__ == "__main__":
    init_db()
