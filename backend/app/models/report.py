"""诊断报告与流转记录。

状态机（四态，与影像科实际操作一致）：
    draft ──提交──▶ pending ──签发──▶ signed
                       └──驳回──▶ rejected ──退回编辑──▶ draft

方案里「通过」与「签发」在影像科常是同一动作（审核通过即已签发），
因此不单独设 approved 态，避免状态膨胀与流转歧义。
"""

from datetime import datetime
from typing import TYPE_CHECKING, Optional

from sqlalchemy import Boolean, DateTime, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin

if TYPE_CHECKING:
    from app.models.patient import Study
    from app.models.user import User

REPORT_STATUS_DRAFT = "draft"
REPORT_STATUS_PENDING = "pending"
REPORT_STATUS_REJECTED = "rejected"
REPORT_STATUS_SIGNED = "signed"


class Report(Base, TimestampMixin):
    """结构化诊断报告。

    内容分三部分（方案第六节）：影像所见、病灶提示、建议。
    其中病灶提示由模型输出自动填充，另外两部分由医师撰写或修改；
    is_ai_draft 标记草稿是否来自模型，供审核时判断人工修改比重。
    """

    __tablename__ = "reports"

    id: Mapped[int] = mapped_column(primary_key=True)
    report_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)

    image_id: Mapped[int] = mapped_column(
        ForeignKey("images.id", ondelete="CASCADE"), nullable=False, index=True
    )
    study_id: Mapped[int | None] = mapped_column(
        ForeignKey("studies.id", ondelete="CASCADE"), index=True
    )
    # 保留产生本报告的分析结果，使结论与推理可对应
    result_id: Mapped[int | None] = mapped_column(
        ForeignKey("analysis_results.id", ondelete="SET NULL"), index=True
    )

    status: Mapped[str] = mapped_column(
        String(16), default=REPORT_STATUS_DRAFT, nullable=False, index=True
    )
    version: Mapped[int] = mapped_column(Integer, default=1, comment="每次提交递增")

    findings: Mapped[str | None] = mapped_column(Text, comment="影像所见")
    impression: Mapped[str | None] = mapped_column(Text, comment="病灶提示，模型自动填充")
    suggestion: Mapped[str | None] = mapped_column(Text, comment="建议")

    is_ai_draft: Mapped[bool] = mapped_column(Boolean, default=False)

    author_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    reviewer_id: Mapped[int | None] = mapped_column(
        ForeignKey("users.id", ondelete="SET NULL"), index=True
    )
    review_comment: Mapped[str | None] = mapped_column(Text, comment="驳回意见")

    submitted_at: Mapped[datetime | None] = mapped_column(DateTime)
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime)
    signed_at: Mapped[datetime | None] = mapped_column(DateTime)

    pdf_path: Mapped[str | None] = mapped_column(String(512), comment="导出归档文件")

    logs: Mapped[list["ReportLog"]] = relationship(
        back_populates="report", cascade="all, delete-orphan"
    )

    # 报表展示要显示姓名而非 ID；两个外键都指向 users，必须显式指定 foreign_keys
    author: Mapped[Optional["User"]] = relationship(foreign_keys=[author_id], lazy="joined")
    reviewer: Mapped[Optional["User"]] = relationship(foreign_keys=[reviewer_id], lazy="joined")

    # 报告列表与详情都需要患者信息，顺带把检查一并带出，避免逐条再查
    study: Mapped[Optional["Study"]] = relationship(lazy="joined")


class ReportLog(Base, TimestampMixin):
    """报告流转日志。

    方案要求「每一次报告修改都记录操作人与时间」，
    因此除状态变更外，正文编辑也落一条 action=edit 的记录。
    """

    __tablename__ = "report_logs"

    id: Mapped[int] = mapped_column(primary_key=True)
    report_id: Mapped[int] = mapped_column(
        ForeignKey("reports.id", ondelete="CASCADE"), nullable=False, index=True
    )
    action: Mapped[str] = mapped_column(
        String(32), nullable=False, comment="create / edit / submit / approve / reject / sign / export"
    )
    from_status: Mapped[str | None] = mapped_column(String(16))
    to_status: Mapped[str | None] = mapped_column(String(16))
    operator_id: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    comment: Mapped[str | None] = mapped_column(Text)

    report: Mapped[Report] = relationship(back_populates="logs")
    operator: Mapped[Optional["User"]] = relationship(foreign_keys=[operator_id], lazy="joined")
