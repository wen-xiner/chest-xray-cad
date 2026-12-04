"""模型统一导出。

导入本包即完成所有实体到 Base.metadata 的注册，
建表与迁移依赖这一副作用，不要删除未使用的导入。
"""

from app.models.analysis import AnalysisResult, AnalysisTask, Lesion
from app.models.audit import AuditLog
from app.models.model_version import InferenceThreshold, ModelVersion
from app.models.patient import ImageRecord, Patient, Study
from app.models.report import (
    REPORT_STATUS_DRAFT,
    REPORT_STATUS_PENDING,
    REPORT_STATUS_REJECTED,
    REPORT_STATUS_SIGNED,
    Report,
    ReportLog,
)
from app.models.user import Permission, Role, User, role_permissions, user_roles

__all__ = [
    # 用户与权限
    "User",
    "Role",
    "Permission",
    "user_roles",
    "role_permissions",
    # 患者与影像
    "Patient",
    "Study",
    "ImageRecord",
    # 分析
    "AnalysisTask",
    "AnalysisResult",
    "Lesion",
    # 报告
    "Report",
    "ReportLog",
    "REPORT_STATUS_DRAFT",
    "REPORT_STATUS_PENDING",
    "REPORT_STATUS_REJECTED",
    "REPORT_STATUS_SIGNED",
    # 模型
    "ModelVersion",
    "InferenceThreshold",
    # 审计
    "AuditLog",
]
