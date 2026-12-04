"""分析任务、分析结果与病灶条目。

三层结构：一个任务（单张或批量）→ 每张影像一条结果 → 每条结果下若干病灶。
模型版本在任务与结果两处都记录，保证「每一次推理都可追溯到具体模型版本」。
"""

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import JSON, Boolean, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.model_version import ModelVersion


class AnalysisTask(Base, TimestampMixin):
    """推理任务。

    单张推理与批量推理共用一张表，靠 task_type 区分；
    批量任务通过 total_count / finished_count 支持进度轮询，
    避免长请求阻塞前端。
    """

    __tablename__ = "analysis_tasks"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_type: Mapped[str] = mapped_column(String(16), default="single", comment="single / batch")
    status: Mapped[str] = mapped_column(
        String(16), default="pending", index=True,
        comment="pending / running / success / failed / canceled",
    )
    model_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="SET NULL"), index=True
    )

    # 待处理影像列表：单张任务存一个元素，批量任务存整批。
    # 不建关联表是因为它属于任务的输入参数，成员本身不需要独立查询；
    # 真正需要按影像查的是结果，走 analysis_results。
    image_ids: Mapped[list | None] = mapped_column(JSON, comment="待推理的影像 ID 列表")
    threshold: Mapped[float] = mapped_column(Float, default=0.5, comment="本次推理的判定阈值")

    total_count: Mapped[int] = mapped_column(Integer, default=1)
    finished_count: Mapped[int] = mapped_column(Integer, default=0)
    progress: Mapped[int] = mapped_column(Integer, default=0, comment="0-100")
    error_message: Mapped[str | None] = mapped_column(Text)

    created_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    started_at: Mapped[datetime | None] = mapped_column(DateTime)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime)

    results: Mapped[list["AnalysisResult"]] = relationship(
        back_populates="task", cascade="all, delete-orphan"
    )
    # 详情接口要一并返回模型版本信息，用 joined 预加载避免逐条查库
    model_version: Mapped[Optional["ModelVersion"]] = relationship(lazy="joined")


class AnalysisResult(Base, TimestampMixin):
    """单幅影像的推理结果，含热力图与掩膜的文件路径。"""

    __tablename__ = "analysis_results"

    id: Mapped[int] = mapped_column(primary_key=True)
    task_id: Mapped[int] = mapped_column(
        ForeignKey("analysis_tasks.id", ondelete="CASCADE"), nullable=False, index=True
    )
    image_id: Mapped[int] = mapped_column(
        ForeignKey("images.id", ondelete="CASCADE"), nullable=False, index=True
    )
    model_version_id: Mapped[int | None] = mapped_column(
        ForeignKey("model_versions.id", ondelete="SET NULL"), index=True
    )

    heatmap_path: Mapped[str | None] = mapped_column(String(512), comment="相对存储根目录")
    mask_path: Mapped[str | None] = mapped_column(String(512))
    inference_ms: Mapped[int | None] = mapped_column(Integer)
    has_finding: Mapped[bool] = mapped_column(Boolean, default=False, comment="是否存在阳性病灶")
    summary: Mapped[str | None] = mapped_column(String(512), comment="结果摘要，供报告草稿引用")

    task: Mapped[AnalysisTask] = relationship(back_populates="results")
    lesions: Mapped[list["Lesion"]] = relationship(
        back_populates="result", cascade="all, delete-orphan"
    )


class Lesion(Base, TimestampMixin):
    """病灶条目。

    定位框与掩膜同时保留：前者对应有边界框标注的类别，
    后者是分割分支的输出，两者互为补充而非替代。
    """

    __tablename__ = "lesions"

    id: Mapped[int] = mapped_column(primary_key=True)
    result_id: Mapped[int] = mapped_column(
        ForeignKey("analysis_results.id", ondelete="CASCADE"), nullable=False, index=True
    )

    label_code: Mapped[str] = mapped_column(String(32), nullable=False, index=True)
    label_name: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False)
    threshold_used: Mapped[float | None] = mapped_column(Float, comment="判定该类别时所用阈值")

    # 归一化坐标（0-1），与影像分辨率解耦，前端按显示尺寸换算
    bbox_x: Mapped[float | None] = mapped_column(Float)
    bbox_y: Mapped[float | None] = mapped_column(Float)
    bbox_w: Mapped[float | None] = mapped_column(Float)
    bbox_h: Mapped[float | None] = mapped_column(Float)

    area_ratio: Mapped[float | None] = mapped_column(Float, comment="掩膜面积占肺野比例")

    result: Mapped[AnalysisResult] = relationship(back_populates="lesions")
