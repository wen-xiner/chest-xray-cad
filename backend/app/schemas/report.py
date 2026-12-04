"""诊断报告相关的出入参。"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ReportLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    action: str
    from_status: str | None = None
    to_status: str | None = None
    operator_id: int | None = None
    comment: str | None = None
    created_at: datetime


class ReportOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    report_no: str
    image_id: int
    study_id: int | None = None
    result_id: int | None = None
    status: str
    status_label: str
    version: int

    # 列表与详情都要直接显示患者与检查号，不必前端再查一次影像
    patient_name: str | None = None
    patient_no: str | None = None
    study_no: str | None = None

    findings: str | None = None
    impression: str | None = None
    suggestion: str | None = None
    is_ai_draft: bool

    author_id: int | None = None
    author_name: str | None = None
    reviewer_id: int | None = None
    reviewer_name: str | None = None
    review_comment: str | None = None

    submitted_at: datetime | None = None
    reviewed_at: datetime | None = None
    signed_at: datetime | None = None
    created_at: datetime
    updated_at: datetime

    pdf_url: str | None = Field(default=None, description="已导出时给出下载地址")


class ReportDetailOut(ReportOut):
    logs: list[ReportLogOut] = Field(default_factory=list)


class ReportListOut(BaseModel):
    items: list[ReportOut]
    total: int
    page: int
    page_size: int
    pages: int


class ReportCreateRequest(BaseModel):
    """创建报告草稿。

    result_id 留空时自动取该影像最新一次分析结果；
    连结果都没有时给一份正常模板草稿，供医师直接手写。
    """

    image_id: int
    result_id: int | None = Field(default=None, description="指定分析结果，留空取最新")
    findings: str | None = Field(default=None, description="留空按模板生成")
    impression: str | None = Field(default=None, description="留空按模型输出填充")
    suggestion: str | None = Field(default=None, description="留空按病灶风险生成")


class ReportUpdateRequest(BaseModel):
    findings: str | None = None
    impression: str | None = None
    suggestion: str | None = None


class ReportRejectRequest(BaseModel):
    comment: str = Field(min_length=1, max_length=500, description="驳回意见，必填")
