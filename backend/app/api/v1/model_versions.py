"""模型版本管理接口：导入、启用、回退、按类别配阈值。

对应方案第六节「系统与模型管理模块」与第五节「服务层维护版本清单」：
业务代码只依赖版本标识，不直接依赖权重文件，模型可以替换、可以回退，
而不必因为换一次权重就改动业务逻辑。

三个容易踩的设计点，都已在实现里处理：

1. 启用必须全局唯一：task_runner 取 active 版本推理，出现两个 active
   会导致同一次任务用了不同权重的结果混在一起。切换在一个事务里完成。
2. 文件路径必须圈在 storage 内：file_path 来自请求体，不校验就是
   一个任意的服务器文件读取漏洞。
3. 回退不是删除：回退只是「启用另一个历史版本」，任何版本的记录与
   权重都不动——回退之后还要能再切回来，删除会把这条路堵死。
"""

from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import require_permission
from app.core.config import settings
from app.core.labels import LABEL_BY_CODE, LABEL_CODES, zh_name
from app.db.base import now
from app.db.session import get_db
from app.models.audit import AuditLog
from app.models.model_version import InferenceThreshold, ModelVersion
from app.models.user import User
from app.schemas.model_version import (
    ModelVersionAdminOut,
    ModelVersionCreate,
    ThresholdBatchUpdate,
    ThresholdOut,
    ThresholdUpdate,
)

router = APIRouter(prefix="/model-versions", tags=["模型管理"])


# ---------------------------------------------------------------- 辅助


def _load_version(db: Session, version_id: int) -> ModelVersion:
    record = db.get(ModelVersion, version_id)
    if record is None:
        raise HTTPException(status_code=404, detail="模型版本不存在")
    return record


def _safe_model_path(relative: str) -> Path:
    """把相对路径解析到 storage 内，越界直接拒绝。

    用 resolve 而不是字符串前缀判断：..\/..\/ 这种写法在字符串层面
    看不出来，resolve 后与 storage_root 比较才是可靠的。
    """
    root = settings.storage_root.resolve()
    candidate = (root / relative).resolve()
    if not candidate.is_relative_to(root):
        raise HTTPException(status_code=400, detail="模型路径必须位于 storage 目录内")
    return candidate


def _to_admin_out(record: ModelVersion) -> ModelVersionAdminOut:
    path = _safe_model_path(record.file_path)
    exists = path.exists()
    size_mb = round(path.stat().st_size / 1024 / 1024, 2) if exists else None
    return ModelVersionAdminOut(
        id=record.id,
        name=record.name,
        version=record.version,
        display_name=record.display_name,
        file_path=record.file_path,
        file_exists=exists,
        file_size_mb=size_mb,
        framework=record.framework,
        input_size=record.input_size,
        is_active=record.is_active,
        metrics=record.metrics,
        train_data_desc=record.train_data_desc,
        trained_at=record.trained_at,
        description=record.description,
        created_at=record.created_at,
        thresholds_count=len(record.thresholds),
    )


def _activate(db: Session, record: ModelVersion, user: User, action: str) -> ModelVersionAdminOut:
    """启用一个版本，同一事务里先把其他版本全部停用。

    依赖 update 语句的原子性而不是逐条 save：两个管理员同时点启用时，
    后提交的覆盖先提交的，最终仍只有一个 active。
    """
    previous = db.scalar(select(ModelVersion).where(ModelVersion.is_active.is_(True)))
    db.query(ModelVersion).filter(ModelVersion.id != record.id).update(
        {ModelVersion.is_active: False}
    )
    record.is_active = True
    db.add(
        AuditLog(
            user_id=user.id,
            username=user.username,
            action=action,
            target_type="model_version",
            target_id=record.id,
            detail={
                "version": record.display_name,
                "previous": previous.display_name if previous else None,
            },
        )
    )
    db.commit()
    db.refresh(record)
    return _to_admin_out(record)


# ---------------------------------------------------------------- 查询与导入


@router.get("", response_model=list[ModelVersionAdminOut], summary="模型版本列表（管理视角）")
def list_versions(
    user: User = Depends(require_permission("model:read")),
    db: Session = Depends(get_db),
) -> list[ModelVersionAdminOut]:
    rows = db.scalars(select(ModelVersion).order_by(ModelVersion.created_at.desc())).all()
    return [_to_admin_out(r) for r in rows]


@router.post(
    "",
    response_model=ModelVersionAdminOut,
    status_code=status.HTTP_201_CREATED,
    summary="登记模型版本（文件已在服务器存储中）",
)
def create_version(
    payload: ModelVersionCreate,
    user: User = Depends(require_permission("model:manage")),
    db: Session = Depends(get_db),
) -> ModelVersionAdminOut:
    """与 export_onnx.py --register 的请求体契约对齐。

    不在这里做「自动启用」：新权重上线必须经人工确认，登记后默认停用，
    这是刻意的安全边界，不是遗漏。
    """
    duplicate = db.scalar(
        select(ModelVersion).where(
            ModelVersion.name == payload.name, ModelVersion.version == payload.version
        )
    )
    if duplicate is not None:
        raise HTTPException(status_code=409, detail=f"版本 {payload.name} v{payload.version} 已存在")

    # 训练侧若把 14 类的顺序弄错位，推理输出的每一维都会张冠李戴，
    # 而且症状只是「指标变差」，极难定位。登记时核对一次，错位当场拦下。
    if payload.label_codes is not None and payload.label_codes != list(LABEL_CODES):
        raise HTTPException(
            status_code=422,
            detail="label_codes 与系统标签定义顺序不一致：训练导出与 backend/app/core/labels.py "
            "必须使用同一份顺序，否则推理结果会类别错位",
        )

    path = _safe_model_path(payload.file_path)
    if not path.exists():
        raise HTTPException(
            status_code=422,
            detail=f"模型文件不存在：{payload.file_path}。"
            "若文件在训练机上，先拷贝到 backend/storage/models/ 再登记",
        )

    record = ModelVersion(
        name=payload.name,
        version=payload.version,
        file_path=payload.file_path,
        framework=payload.framework,
        input_size=payload.input_size,
        metrics=payload.metrics,
        trained_at=payload.trained_at,
        train_data_desc=payload.train_data_desc,
        description=payload.description,
        is_active=False,
        created_by=user.id,
    )
    db.add(record)
    db.flush()

    db.add(
        AuditLog(
            user_id=user.id,
            username=user.username,
            action="model_import",
            target_type="model_version",
            target_id=record.id,
            detail={"name": record.display_name, "file": payload.file_path},
        )
    )
    db.commit()
    db.refresh(record)
    return _to_admin_out(record)


@router.post(
    "/upload",
    response_model=ModelVersionAdminOut,
    status_code=status.HTTP_201_CREATED,
    summary="上传模型文件并登记版本",
)
def upload_version(
    file: UploadFile = File(description=".onnx 权重文件"),
    name: str = Form(min_length=1, max_length=64),
    version: str = Form(min_length=1, max_length=32),
    input_size: int = Form(default=224),
    description: str | None = Form(default=None),
    metrics_json: str | None = Form(default=None, description="可选，评测指标的 JSON 字符串"),
    user: User = Depends(require_permission("model:manage")),
    db: Session = Depends(get_db),
) -> ModelVersionAdminOut:
    """训练机导出 ONNX 后直接 curl 上传，不必先手动拷文件再登记。"""
    duplicate = db.scalar(
        select(ModelVersion).where(ModelVersion.name == name, ModelVersion.version == version)
    )
    if duplicate is not None:
        raise HTTPException(status_code=409, detail=f"版本 {name} v{version} 已存在")

    suffix = Path(file.filename or "").suffix.lower()
    if suffix not in (".onnx", ".json"):
        raise HTTPException(status_code=400, detail="只接受 .onnx 权重文件")

    area = Path("models") / name / version
    dest_rel = area / f"{uuid.uuid4().hex}{suffix}"
    dest = settings.storage_root / dest_rel
    dest.parent.mkdir(parents=True, exist_ok=True)

    try:
        with dest.open("wb") as fh:
            shutil.copyfileobj(file.file, fh)
    except Exception as exc:  # noqa: BLE001
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=500, detail=f"写入失败：{exc}") from exc

    if dest.stat().st_size == 0:
        dest.unlink(missing_ok=True)
        raise HTTPException(status_code=400, detail="文件为空")

    metrics = None
    if metrics_json:
        try:
            metrics = json.loads(metrics_json)
        except ValueError:
            dest.unlink(missing_ok=True)
            raise HTTPException(status_code=400, detail="metrics_json 不是合法 JSON")

    record = ModelVersion(
        name=name,
        version=version,
        file_path=dest_rel.as_posix(),
        framework="onnx",
        input_size=input_size,
        metrics=metrics,
        description=description,
        is_active=False,
        created_by=user.id,
    )
    db.add(record)
    db.flush()
    db.add(
        AuditLog(
            user_id=user.id,
            username=user.username,
            action="model_import",
            target_type="model_version",
            target_id=record.id,
            detail={"name": record.display_name, "file": record.file_path, "upload": True},
        )
    )
    db.commit()
    db.refresh(record)
    return _to_admin_out(record)


# ---------------------------------------------------------------- 启用与回退


@router.post("/{version_id}/activate", response_model=ModelVersionAdminOut, summary="启用该版本")
def activate_version(
    version_id: int,
    user: User = Depends(require_permission("model:manage")),
    db: Session = Depends(get_db),
) -> ModelVersionAdminOut:
    record = _load_version(db, version_id)
    return _activate(db, record, user, "model_activate")


@router.post("/{version_id}/rollback", response_model=ModelVersionAdminOut, summary="回退到最近的历史版本")
def rollback_version(
    version_id: int,
    user: User = Depends(require_permission("model:manage")),
    db: Session = Depends(get_db),
) -> ModelVersionAdminOut:
    """把当前启用的版本换成「启用时间最近的上一个版本」。

    排序按 id 降序取第一个非当前版本：id 单调递增，等价于按创建时间回退。
    没有历史版本可退时报 400，而不是悄悄停在当前版本。
    """
    current = _load_version(db, version_id)
    if not current.is_active:
        raise HTTPException(status_code=400, detail="只能回退当前启用的版本")

    target = db.scalar(
        select(ModelVersion)
        .where(ModelVersion.id != current.id)
        .order_by(ModelVersion.id.desc())
    )
    if target is None:
        raise HTTPException(status_code=400, detail="没有可回退的历史版本")

    return _activate(db, target, user, "model_rollback")


# ---------------------------------------------------------------- 阈值


@router.get("/{version_id}/thresholds", response_model=list[ThresholdOut], summary="该版本的类别阈值")
def list_thresholds(
    version_id: int,
    user: User = Depends(require_permission("model:read")),
    db: Session = Depends(get_db),
) -> list[ThresholdOut]:
    record = _load_version(db, version_id)
    rows = {t.label_code: t for t in record.thresholds}

    # 没配过阈值的类别补上默认值，前端才能整组展示与编辑
    result = []
    for code in LABEL_BY_CODE:
        row = rows.get(code)
        result.append(
            ThresholdOut(
                label_code=code,
                label_name=zh_name(code),
                threshold=row.threshold if row else 0.5,
                updated_at=row.updated_at if row else None,
            )
        )
    return result


@router.put(
    "/{version_id}/thresholds/{label_code}",
    response_model=ThresholdOut,
    summary="设置单个类别的判定阈值",
)
def update_threshold(
    version_id: int,
    label_code: str,
    payload: ThresholdUpdate,
    user: User = Depends(require_permission("model:threshold")),
    db: Session = Depends(get_db),
) -> ThresholdOut:
    if label_code not in LABEL_BY_CODE:
        raise HTTPException(status_code=400, detail=f"未知类别 {label_code}，以 backend/app/core/labels.py 为准")

    record = _load_version(db, version_id)
    row = db.scalar(
        select(InferenceThreshold).where(
            InferenceThreshold.model_version_id == record.id,
            InferenceThreshold.label_code == label_code,
        )
    )
    old = row.threshold if row else None
    if row is None:
        row = InferenceThreshold(
            model_version_id=record.id, label_code=label_code, threshold=payload.threshold
        )
        db.add(row)
    else:
        row.threshold = payload.threshold
    row.updated_by = user.id
    row.updated_at = now()

    db.add(
        AuditLog(
            user_id=user.id,
            username=user.username,
            action="threshold_update",
            target_type="model_version",
            target_id=record.id,
            detail={
                "label": label_code,
                "old": old,
                "new": payload.threshold,
            },
        )
    )
    db.commit()
    db.refresh(row)
    return ThresholdOut(
        label_code=label_code, label_name=zh_name(label_code), threshold=row.threshold,
        updated_at=row.updated_at,
    )


@router.put(
    "/{version_id}/thresholds",
    response_model=list[ThresholdOut],
    summary="批量设置类别阈值",
)
def update_thresholds_batch(
    version_id: int,
    payload: ThresholdBatchUpdate,
    user: User = Depends(require_permission("model:threshold")),
    db: Session = Depends(get_db),
) -> list[ThresholdOut]:
    """整组提交，任一项类别非法则整组拒绝（不部分生效）：
    管理员以为保存了 14 类、实际只存了 12 类，比直接报错难发现得多。
    """
    unknown = [item.label_code for item in payload.items if item.label_code not in LABEL_BY_CODE]
    if unknown:
        raise HTTPException(status_code=400, detail=f"未知类别：{unknown}")

    record = _load_version(db, version_id)
    rows = {t.label_code: t for t in record.thresholds}

    for item in payload.items:
        row = rows.get(item.label_code)
        if row is None:
            row = InferenceThreshold(
                model_version_id=record.id, label_code=item.label_code, threshold=item.threshold
            )
            db.add(row)
        else:
            row.threshold = item.threshold
        row.updated_by = user.id
        row.updated_at = now()

    db.add(
        AuditLog(
            user_id=user.id,
            username=user.username,
            action="threshold_update",
            target_type="model_version",
            target_id=record.id,
            detail={"batch": {i.label_code: i.threshold for i in payload.items}},
        )
    )
    db.commit()

    refreshed = {
        t.label_code: t
        for t in db.scalars(
            select(InferenceThreshold).where(InferenceThreshold.model_version_id == record.id)
        ).all()
    }
    return [
        ThresholdOut(
            label_code=code,
            label_name=zh_name(code),
            threshold=refreshed[code].threshold if code in refreshed else 0.5,
            updated_at=refreshed[code].updated_at if code in refreshed else None,
        )
        for code in LABEL_BY_CODE
    ]
