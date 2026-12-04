"""智能分析接口。

任务提交后立即返回，由后台线程池执行，前端轮询任务详情拿进度。
这样批量推理不会因为长请求阻塞，也是方案里"前端通过任务标识轮询进度"的实现。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import require_permission
from app.core.config import settings
from app.core.labels import zh_name
from app.db.session import get_db
from app.models.analysis import AnalysisResult, AnalysisTask, Lesion
from app.models.model_version import ModelVersion
from app.models.patient import ImageRecord
from app.models.user import User
from app.schemas.analysis import (
    AnalysisResultOut,
    AnalysisTaskDetailOut,
    AnalysisTaskListOut,
    AnalysisTaskOut,
    CreateAnalysisRequest,
    LesionOut,
    ModelVersionBrief,
)
from app.services.task_runner import task_runner

router = APIRouter(prefix="/analyses", tags=["智能分析"])


def _abs(relative: str | None):
    return settings.storage_root / relative if relative else None


def _lesion_out(lesion: Lesion) -> LesionOut:
    data = LesionOut.model_validate(lesion)
    if not data.label_name:
        data.label_name = zh_name(lesion.label_code)
    return data


def _result_out(result: AnalysisResult) -> AnalysisResultOut:
    return AnalysisResultOut(
        id=result.id,
        task_id=result.task_id,
        image_id=result.image_id,
        model_version_id=result.model_version_id,
        inference_ms=result.inference_ms,
        has_finding=result.has_finding,
        summary=result.summary,
        created_at=result.created_at,
        lesions=[_lesion_out(item) for item in result.lesions],
        heatmap_url=(
            f"{settings.api_v1_prefix}/analyses/results/{result.id}/heatmap"
            if result.heatmap_path
            else None
        ),
        mask_url=(
            f"{settings.api_v1_prefix}/analyses/results/{result.id}/mask"
            if result.mask_path
            else None
        ),
    )


def _task_out(task: AnalysisTask) -> AnalysisTaskOut:
    data = AnalysisTaskOut.model_validate(task)
    data.image_ids = list(task.image_ids or [])
    return data


def _load_task(db: Session, task_id: int) -> AnalysisTask:
    task = db.scalar(
        select(AnalysisTask)
        .options(joinedload(AnalysisTask.model_version))
        .where(AnalysisTask.id == task_id)
    )
    if task is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="任务不存在")
    return task


@router.post(
    "",
    response_model=AnalysisTaskOut,
    status_code=status.HTTP_202_ACCEPTED,
    summary="创建分析任务（单张或批量）",
)
def create_analysis(
    payload: CreateAnalysisRequest,
    user: User = Depends(require_permission("analysis:create")),
    db: Session = Depends(get_db),
) -> AnalysisTaskOut:
    # 去重但保持顺序，避免同一张被重复推理
    image_ids = list(dict.fromkeys(payload.image_ids))

    images = db.scalars(select(ImageRecord).where(ImageRecord.id.in_(image_ids))).all()
    found = {image.id: image for image in images}
    missing = [i for i in image_ids if i not in found]
    if missing:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"影像不存在：{missing}",
        )

    # 技师判定不合格的影像不进入推理，避免浪费算力并污染统计
    rejected = [i for i in image_ids if found[i].quality_status == "rejected"]
    if rejected:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"影像已被初检驳回，不能提交分析：{rejected}",
        )

    if payload.model_version_id:
        version = db.get(ModelVersion, payload.model_version_id)
        if version is None:
            raise HTTPException(status_code=404, detail="模型版本不存在")
    else:
        version = db.scalar(select(ModelVersion).where(ModelVersion.is_active.is_(True)))
        if version is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="没有启用的模型版本，请先在系统与模型管理中导入",
            )

    threshold = payload.threshold
    if threshold is None:
        threshold = settings.default_confidence_threshold

    task = AnalysisTask(
        task_type="single" if len(image_ids) == 1 else "batch",
        status="pending",
        model_version_id=version.id,
        image_ids=image_ids,
        threshold=threshold,
        total_count=len(image_ids),
        finished_count=0,
        progress=0,
        created_by=user.id,
    )
    db.add(task)
    db.commit()
    db.refresh(task)

    task_runner.submit(task.id)
    return _task_out(task)


@router.get("", response_model=AnalysisTaskListOut, summary="任务列表")
def list_tasks(
    status_filter: str | None = Query(default=None, alias="status", description="任务状态"),
    image_id: int | None = Query(default=None, description="包含该影像的任务"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: User = Depends(require_permission("analysis:read")),
    db: Session = Depends(get_db),
) -> AnalysisTaskListOut:
    stmt = select(AnalysisTask).options(joinedload(AnalysisTask.model_version))
    count_stmt = select(func.count(AnalysisTask.id))

    if status_filter:
        stmt = stmt.where(AnalysisTask.status == status_filter)
        count_stmt = count_stmt.where(AnalysisTask.status == status_filter)

    total = db.scalar(count_stmt) or 0
    rows = db.scalars(
        stmt.order_by(AnalysisTask.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).unique().all()

    # image_id 过滤在内存里做：image_ids 是 JSON 列，跨库的包含查询写法不一致，
    # 单机原型的数据量下按页过滤足够，换成 MySQL 后可改为 JSON_CONTAINS
    if image_id is not None:
        rows = [r for r in rows if image_id in (r.image_ids or [])]
        total = len(rows)

    pages = (total + page_size - 1) // page_size if total else 0
    return AnalysisTaskListOut(
        items=[_task_out(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


@router.get("/model-versions", response_model=list[ModelVersionBrief], summary="可用模型版本")
def list_model_versions(
    user: User = Depends(require_permission("analysis:read")),
    db: Session = Depends(get_db),
) -> list[ModelVersionBrief]:
    rows = db.scalars(select(ModelVersion).order_by(ModelVersion.id.desc())).all()
    return [ModelVersionBrief.model_validate(r) for r in rows]


@router.get("/results/{result_id}/heatmap", summary="结果热力图")
def get_heatmap(
    result_id: int,
    user: User = Depends(require_permission("analysis:read")),
    db: Session = Depends(get_db),
) -> FileResponse:
    result = db.get(AnalysisResult, result_id)
    if result is None:
        raise HTTPException(status_code=404, detail="分析结果不存在")
    path = _abs(result.heatmap_path)
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="热力图文件缺失")
    return FileResponse(path, media_type="image/png")


@router.get("/results/{result_id}/mask", summary="结果病灶掩膜")
def get_mask(
    result_id: int,
    user: User = Depends(require_permission("analysis:read")),
    db: Session = Depends(get_db),
) -> FileResponse:
    result = db.get(AnalysisResult, result_id)
    if result is None:
        raise HTTPException(status_code=404, detail="分析结果不存在")
    path = _abs(result.mask_path)
    if path is None or not path.exists():
        raise HTTPException(status_code=404, detail="掩膜文件缺失")
    return FileResponse(path, media_type="image/png")


@router.get(
    "/images/{image_id}/results",
    response_model=list[AnalysisResultOut],
    summary="某张影像的历史分析结果",
)
def list_results_by_image(
    image_id: int,
    limit: int = Query(default=10, ge=1, le=50),
    user: User = Depends(require_permission("analysis:read")),
    db: Session = Depends(get_db),
) -> list[AnalysisResultOut]:
    rows = db.scalars(
        select(AnalysisResult)
        .options(joinedload(AnalysisResult.lesions))
        .where(AnalysisResult.image_id == image_id)
        .order_by(AnalysisResult.id.desc())
        .limit(limit)
    ).unique().all()
    return [_result_out(r) for r in rows]


@router.get("/{task_id}", response_model=AnalysisTaskDetailOut, summary="任务详情与进度")
def get_task(
    task_id: int,
    user: User = Depends(require_permission("analysis:read")),
    db: Session = Depends(get_db),
) -> AnalysisTaskDetailOut:
    task = _load_task(db, task_id)
    results = db.scalars(
        select(AnalysisResult)
        .options(joinedload(AnalysisResult.lesions))
        .where(AnalysisResult.task_id == task_id)
        .order_by(AnalysisResult.id)
    ).unique().all()

    detail = AnalysisTaskDetailOut(**_task_out(task).model_dump())
    detail.results = [_result_out(r) for r in results]
    return detail


@router.get(
    "/{task_id}/results", response_model=list[AnalysisResultOut], summary="任务的结果列表"
)
def get_task_results(
    task_id: int,
    user: User = Depends(require_permission("analysis:read")),
    db: Session = Depends(get_db),
) -> list[AnalysisResultOut]:
    _load_task(db, task_id)
    rows = db.scalars(
        select(AnalysisResult)
        .options(joinedload(AnalysisResult.lesions))
        .where(AnalysisResult.task_id == task_id)
        .order_by(AnalysisResult.id)
    ).unique().all()
    return [_result_out(r) for r in rows]


@router.post("/{task_id}/cancel", response_model=AnalysisTaskOut, summary="取消任务")
def cancel_task(
    task_id: int,
    user: User = Depends(require_permission("analysis:create")),
    db: Session = Depends(get_db),
) -> AnalysisTaskOut:
    task = _load_task(db, task_id)

    if task.status in ("success", "failed", "canceled"):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"任务已处于 {task.status} 状态，无法取消",
        )

    if task.status == "pending":
        # 还没开始跑，直接置为已取消，worker 取到时会跳过
        task.status = "canceled"
        db.commit()
        db.refresh(task)
        return _task_out(task)

    # 运行中：置标记，由 worker 在两张影像之间退出
    task_runner.request_cancel(task_id)
    db.refresh(task)
    return _task_out(task)
