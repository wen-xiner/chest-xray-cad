"""模型版本与推理阈值。

方案第五、六节要求：模型以独立于业务代码的方式接入，业务只依赖版本标识，
因此权重路径、输入尺寸、评测指标都记在版本表里，支持启用与回退。
"""

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class ModelVersion(Base, TimestampMixin):
    """模型版本清单。

    is_active 由业务层保证全局唯一（切换时先置旧版本为 False），
    不建数据库级唯一索引是因为 SQLite 与 MySQL 的部分索引语法不通用。
    """

    __tablename__ = "model_versions"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[str] = mapped_column(String(32), nullable=False)
    file_path: Mapped[str] = mapped_column(String(512), nullable=False, comment="ONNX 权重路径")
    framework: Mapped[str] = mapped_column(String(16), default="onnx")
    input_size: Mapped[int] = mapped_column(Integer, default=224)

    # 训练溯源：数据、时间、指标，回退与对比时要用
    train_data_desc: Mapped[str | None] = mapped_column(String(255))
    trained_at: Mapped[datetime | None] = mapped_column(DateTime)
    metrics: Mapped[dict | None] = mapped_column(
        JSON, comment="如 {auc_macro: 0.81, dice: 0.72}"
    )

    is_active: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    description: Mapped[str | None] = mapped_column(Text)
    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    thresholds: Mapped[list["InferenceThreshold"]] = relationship(
        back_populates="model_version", cascade="all, delete-orphan"
    )

    @property
    def display_name(self) -> str:
        return f"{self.name} v{self.version}"


class InferenceThreshold(Base, TimestampMixin):
    """按类别设置的判定阈值。

    各类别样本量差异极大（疝类训练仅 141 例），全局单一阈值不合适，
    因此阈值按版本 × 类别存，管理员可单独调整。
    """

    __tablename__ = "inference_thresholds"

    id: Mapped[int] = mapped_column(primary_key=True)
    model_version_id: Mapped[int] = mapped_column(
        ForeignKey("model_versions.id", ondelete="CASCADE"), nullable=False, index=True
    )
    label_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    threshold: Mapped[float] = mapped_column(Float, default=0.5, nullable=False)
    updated_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    model_version: Mapped[ModelVersion] = relationship(back_populates="thresholds")
