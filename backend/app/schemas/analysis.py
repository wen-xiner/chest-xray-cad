"""智能分析相关的出入参。"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class LesionOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    label_code: str
    label_name: str
    confidence: float
    threshold_used: float | None = None
    bbox_x: float | None = None
    bbox_y: float | None = None
    bbox_w: float | None = None
    bbox_h: float | None = None
    area_ratio: float | None = None


class AnalysisResultOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_id: int
    image_id: int
    model_version_id: int | None = None
    inference_ms: int | None = None
    has_finding: bool
    summary: str | None = None
    created_at: datetime

    lesions: list[LesionOut] = Field(default_factory=list)
    heatmap_url: str | None = Field(default=None, description="热力图地址，与原图同尺寸")
    mask_url: str | None = Field(default=None, description="病灶掩膜地址")


class ModelVersionBrief(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    version: str
    framework: str
    input_size: int
    is_active: bool
    metrics: dict | None = None
    description: str | None = None
    train_data_desc: str | None = None
    trained_at: datetime | None = None
    created_at: datetime | None = None


class AnalysisTaskOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    task_type: str
    status: str
    progress: int
    total_count: int
    finished_count: int
    threshold: float
    image_ids: list[int] | None = None
    error_message: str | None = None
    created_by: int | None = None
    model_version_id: int | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime

    model_version: ModelVersionBrief | None = None


class AnalysisTaskDetailOut(AnalysisTaskOut):
    results: list[AnalysisResultOut] = Field(default_factory=list)


class AnalysisTaskListOut(BaseModel):
    items: list[AnalysisTaskOut]
    total: int
    page: int
    page_size: int
    pages: int


class CreateAnalysisRequest(BaseModel):
    """创建分析任务。

    单张传一个 image_id，批量传多个；两者走同一接口，
    由服务端按数量判定 task_type，避免两套几乎相同的入参。
    """

    image_ids: list[int] = Field(min_length=1, max_length=200, description="待推理的影像 ID")
    threshold: float | None = Field(
        default=None, ge=0.0, le=1.0, description="判定阈值，留空按模型版本默认值"
    )
    model_version_id: int | None = Field(default=None, description="留空使用当前启用版本")
