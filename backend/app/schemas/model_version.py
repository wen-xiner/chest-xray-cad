"""模型版本管理相关的出入参。

导入接口的请求体与 ml/scripts/export_onnx.py 的 --register 契约逐字段对齐，
改任何一侧都要同步另一侧，否则训练完的权重登记不进来。
"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field


class ModelVersionCreate(BaseModel):
    """登记一个已存在于服务器存储中的模型文件。

    file_path 相对 backend/storage（如 models/resnet50_mtl/cls.onnx），
    服务端会校验路径不越界、文件真实存在——登记一个不存在的路径
    会让推理在运行时才报错，排查成本远高于登记时直接拦下。
    """

    name: str = Field(min_length=1, max_length=64)
    version: str = Field(min_length=1, max_length=32)
    file_path: str = Field(min_length=1, max_length=512)
    framework: str = Field(default="onnx", max_length=16)
    input_size: int = Field(default=224, ge=32, le=1024)
    metrics: dict | None = None
    trained_at: datetime | None = None
    train_data_desc: str | None = Field(default=None, max_length=255)
    description: str | None = None
    # 可选；提供了就校验与后端标签定义顺序一致，防止类别错位
    label_codes: list[str] | None = None


class ModelVersionAdminOut(BaseModel):
    """管理视角的版本信息，比 ModelVersionBrief 多文件状态与阈值数。"""

    model_config = ConfigDict(from_attributes=True)

    id: int
    name: str
    version: str
    display_name: str
    file_path: str
    file_exists: bool = False
    file_size_mb: float | None = None
    framework: str
    input_size: int
    is_active: bool
    metrics: dict | None = None
    train_data_desc: str | None = None
    trained_at: datetime | None = None
    description: str | None = None
    created_at: datetime
    thresholds_count: int = 0


class ThresholdOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    label_code: str
    label_name: str | None = None
    threshold: float
    updated_at: datetime | None = None


class ThresholdUpdate(BaseModel):
    threshold: float = Field(ge=0.0, le=1.0, description="sigmoid 概率判定阈值")


class ThresholdItem(BaseModel):
    label_code: str
    threshold: float = Field(ge=0.0, le=1.0)


class ThresholdBatchUpdate(BaseModel):
    """一次提交整组阈值，前端「保存全部」用；逐类单改走 PUT 单项接口。

    语义是全有或全无：任一类别非法则整组拒绝，避免管理员以为存了
    14 类、实际只生效一部分这种静默丢失。
    """

    items: list[ThresholdItem] = Field(min_length=1, max_length=64)
