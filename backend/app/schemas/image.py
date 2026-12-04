"""影像相关的出入参。"""

from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field


class PatientBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    patient_no: str
    name: str
    gender: str | None = None
    birth_date: date | None = None


class StudyBrief(BaseModel):
    """检查摘要。

    view_position 单独暴露：胸片 PA / AP 两种体位的肺野形状不同，
    前端展示与后续按体位分层统计都要用。

    accession_no 也一并给出：study_no 对院内上传的 DICOM 来说存的是
    StudyInstanceUID（几十位），直接展示会撑爆表格；申请号才是人看得懂的编号。
    """

    model_config = ConfigDict(from_attributes=True)

    id: int
    study_no: str
    accession_no: str | None = None
    study_date: datetime | None = None
    modality: str | None = None
    body_part: str | None = None
    view_position: str | None = None
    device_name: str | None = None
    institution: str | None = None

    @property
    def display_no(self) -> str:
        """给人看的检查号：优先申请号，缺失时回退到 study_no。"""
        return self.accession_no or self.study_no


class ImageOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    file_name: str
    file_format: str
    file_size: int | None = None

    width: int | None = None
    height: int | None = None
    bits_allocated: int | None = None
    photometric: str | None = None
    window_center: float | None = None
    window_width: float | None = None
    pixel_spacing: float | None = None

    quality_status: str
    quality_note: str | None = None
    uploaded_at: datetime | None = None
    created_at: datetime

    patient: PatientBrief | None = None
    study: StudyBrief | None = None

    # 前端可直接使用的资源地址，避免自己拼路径
    thumbnail_url: str | None = Field(default=None, description="缩略图地址")
    pixel_url: str | None = Field(default=None, description="原图流地址")


class ImageListOut(BaseModel):
    items: list[ImageOut]
    total: int
    page: int
    page_size: int
    pages: int


class UploadItemResult(BaseModel):
    """单张上传结果。批量上传时逐张返回，允许部分失败。"""

    success: bool
    file_name: str
    image: ImageOut | None = None
    error: str | None = None
    skipped: bool = Field(default=False, description="因重复或批次内重名而跳过")
    warnings: list[str] = Field(default_factory=list)


class BatchUploadOut(BaseModel):
    total: int
    succeeded: int
    failed: int
    skipped: int = Field(default=0, description="同一检查下重复的文件")
    items: list[UploadItemResult]


class QualityUpdate(BaseModel):
    """技师影像质量初检。"""

    status: str = Field(pattern="^(pending|passed|rejected)$")
    note: str | None = Field(default=None, max_length=255)


class ImageStatsOut(BaseModel):
    total: int
    pending: int = Field(description="待初检")
    passed: int
    rejected: int
    today_uploaded: int
