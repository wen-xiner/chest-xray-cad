"""影像数据管理接口。

覆盖方案的影像模块：单张/批量上传、元数据解析入库、组合检索与分页、
缩略图与原图流、技师质量初检、删除。

两条读取分支：
- DICOM：患者与检查信息从标签自动提取，表单字段仅作兜底
- PNG：无任何标签，患者与检查信息必须由表单提供
"""

from __future__ import annotations

import json
import shutil
import uuid
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Annotated

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import require_permission
from app.core.config import settings
from app.db.base import now
from app.db.session import get_db
from app.models.audit import AuditLog
from app.models.patient import ImageRecord, Patient, Study
from app.models.user import User
from app.schemas.image import (
    BatchUploadOut,
    ImageListOut,
    ImageOut,
    ImageStatsOut,
    PatientBrief,
    QualityUpdate,
    StudyBrief,
    UploadItemResult,
)
from app.services import imaging

router = APIRouter(prefix="/images", tags=["影像管理"])

THUMB_DIR = "cache/thumbnails"
PREVIEW_DIR = "cache/previews"


class UploadForm(BaseModel):
    """上传时补齐 DICOM 缺失的字段。PNG 必须提供 patient_no 与 study_no。"""

    patient_no: str | None = None
    patient_name: str | None = None
    gender: str | None = None
    birth_date: str | None = None
    study_no: str | None = None
    study_date: str | None = None
    view_position: str | None = None
    accession_no: str | None = None
    institution: str | None = None


# ---------------------------------------------------------------- 辅助


def _parse_date(text: str | None) -> date | None:
    """兼容 2026-01-01 与 20260101 两种写法。"""
    if not text:
        return None
    cleaned = text.strip().replace("-", "").replace("/", "")
    if len(cleaned) != 8 or not cleaned.isdigit():
        return None
    try:
        return date(int(cleaned[0:4]), int(cleaned[4:6]), int(cleaned[6:8]))
    except ValueError:
        return None


def _abs_path(relative: str | None) -> Path | None:
    if not relative:
        return None
    return settings.storage_root / relative


def _to_out(image: ImageRecord) -> ImageOut:
    study = image.study
    patient = study.patient if study else None
    return ImageOut(
        id=image.id,
        file_name=image.file_name,
        file_format=image.file_format,
        file_size=image.file_size,
        width=image.width,
        height=image.height,
        bits_allocated=image.bits_allocated,
        photometric=image.photometric,
        window_center=image.window_center,
        window_width=image.window_width,
        pixel_spacing=image.pixel_spacing,
        quality_status=image.quality_status,
        quality_note=image.quality_note,
        uploaded_at=image.uploaded_at,
        created_at=image.created_at,
        patient=PatientBrief.model_validate(patient) if patient else None,
        study=StudyBrief.model_validate(study) if study else None,
        thumbnail_url=f"{settings.api_v1_prefix}/images/{image.id}/thumbnail",
        pixel_url=f"{settings.api_v1_prefix}/images/{image.id}/pixel",
    )


def _get_or_create_patient(db: Session, patient_no: str, form: UploadForm, probe) -> Patient:
    patient = db.scalar(select(Patient).where(Patient.patient_no == patient_no))
    if patient is not None:
        return patient

    patient = Patient(
        patient_no=patient_no,
        name=probe.patient_name or form.patient_name or patient_no,
        gender=probe.patient_gender or form.gender,
        birth_date=probe.patient_birth_date or _parse_date(form.birth_date),
    )
    db.add(patient)
    db.flush()
    return patient


def _get_or_create_study(
    db: Session, patient: Patient, study_no: str, form: UploadForm, probe
) -> tuple[Study, bool]:
    study = db.scalar(select(Study).where(Study.study_no == study_no))
    if study is not None:
        return study, False

    study_date_value = probe.study_datetime
    if study_date_value is None:
        parsed = _parse_date(form.study_date)
        if parsed is not None:
            study_date_value = datetime(parsed.year, parsed.month, parsed.day)

    study = Study(
        patient_id=patient.id,
        study_no=study_no,
        modality=probe.modality or "CR",
        body_part=probe.body_part or "CHEST",
        study_date=study_date_value,
        view_position=probe.view_position or form.view_position,
        device_name=probe.device_name,
        device_serial=probe.device_serial,
        institution=probe.institution or form.institution,
        accession_no=probe.accession_no or form.accession_no,
    )
    db.add(study)
    db.flush()
    return study, True


def _ingest(
    db: Session,
    upload: UploadFile,
    form: UploadForm,
    user: User,
    seen_files: set[tuple[int, str, int]],
) -> UploadItemResult:
    """单张影像落盘、解析、入库。失败时清理已写文件并返回错误，不抛异常。"""
    original_name = upload.filename or "unnamed"
    suffix = Path(original_name).suffix.lower()

    allowed = imaging.DICOM_SUFFIXES | imaging.RASTER_SUFFIXES
    if suffix not in allowed:
        return UploadItemResult(
            success=False,
            file_name=original_name,
            error=f"不支持的格式 {suffix or '(无后缀)'}，仅接受 DICOM 或图片",
        )

    limit = settings.max_upload_mb * 1024 * 1024
    token = uuid.uuid4().hex
    area = Path("images") / datetime.now().strftime("%Y/%m")
    dest_rel = area / f"{token}{suffix}"
    dest = settings.storage_root / dest_rel
    dest.parent.mkdir(parents=True, exist_ok=True)

    try:
        with dest.open("wb") as fh:
            shutil.copyfileobj(upload.file, fh)
    except Exception as exc:  # noqa: BLE001
        dest.unlink(missing_ok=True)
        return UploadItemResult(success=False, file_name=original_name, error=f"写入失败：{exc}")

    real_size = dest.stat().st_size
    if real_size == 0:
        dest.unlink(missing_ok=True)
        return UploadItemResult(success=False, file_name=original_name, error="文件为空")
    if real_size > limit:
        dest.unlink(missing_ok=True)
        return UploadItemResult(
            success=False,
            file_name=original_name,
            error=f"文件超过上限 {settings.max_upload_mb}MB",
        )

    try:
        probe = imaging.probe(dest)
    except imaging.ImageSourceError as exc:
        dest.unlink(missing_ok=True)
        return UploadItemResult(success=False, file_name=original_name, error=str(exc))

    # 患者与检查标识：DICOM 标签优先，缺失时用表单
    patient_no = probe.patient_id or form.patient_no
    if not patient_no:
        dest.unlink(missing_ok=True)
        return UploadItemResult(
            success=False,
            file_name=original_name,
            error="缺少患者标识：该文件不含 PatientID，需在表单中提供 patient_no",
        )

    study_no = probe.study_instance_uid or form.study_no or probe.accession_no
    if not study_no:
        dest.unlink(missing_ok=True)
        return UploadItemResult(
            success=False,
            file_name=original_name,
            error="缺少检查标识：该文件不含 StudyInstanceUID，需在表单中提供 study_no",
        )

    patient = _get_or_create_patient(db, patient_no, form, probe)
    study, _ = _get_or_create_study(db, patient, study_no, form, probe)

    # 同一检查下同名同大小视为重复，避免批量上传时反复入同一张
    duplicate_key = (study.id, original_name, real_size)
    if duplicate_key in seen_files:
        dest.unlink(missing_ok=True)
        return UploadItemResult(
            success=False, file_name=original_name, skipped=True, error="本批次内重复，已跳过"
        )
    existing = db.scalar(
        select(ImageRecord).where(
            ImageRecord.study_id == study.id,
            ImageRecord.file_name == original_name,
            ImageRecord.file_size == real_size,
        )
    )
    if existing is not None:
        dest.unlink(missing_ok=True)
        return UploadItemResult(
            success=False, file_name=original_name, skipped=True, error="该检查下已存在同一文件，已跳过"
        )
    seen_files.add(duplicate_key)

    thumb_rel = Path(THUMB_DIR) / f"{token}.png"
    preview_rel = Path(PREVIEW_DIR) / f"{token}.png"
    warnings = list(probe.warnings)

    record = ImageRecord(
        study_id=study.id,
        file_path=dest_rel.as_posix(),
        file_name=original_name,
        file_format=probe.file_format,
        file_size=real_size,
        width=probe.width,
        height=probe.height,
        bits_allocated=probe.bits_allocated,
        photometric=probe.photometric,
        window_center=probe.window_center,
        window_width=probe.window_width,
        pixel_spacing=probe.pixel_spacing,
        quality_status="pending",
        uploaded_by=user.id,
        uploaded_at=now(),
    )

    try:
        thumb_size = imaging.make_thumbnail(dest, settings.storage_root / thumb_rel)
        imaging.make_cache(dest, settings.storage_root / preview_rel, size=512)
        record.thumbnail_path = thumb_rel.as_posix()
        record.cache_path = preview_rel.as_posix()
    except imaging.ImageSourceError as exc:
        # 缩略图失败不影响入库，但要让调用方知道
        warnings.append(f"缩略图生成失败：{exc}")
        thumb_size = None

    db.add(record)
    db.flush()

    db.add(
        AuditLog(
            user_id=user.id,
            username=user.username,
            action="image_upload",
            target_type="image",
            target_id=record.id,
            detail={
                "file_name": original_name,
                "format": probe.file_format,
                "study_no": study_no,
                "thumb": thumb_size,
            },
        )
    )
    db.commit()
    db.refresh(record)

    return UploadItemResult(success=True, file_name=original_name, image=_to_out(record), warnings=warnings)


# ---------------------------------------------------------------- 接口


@router.post(
    "/upload",
    response_model=UploadItemResult,
    status_code=status.HTTP_201_CREATED,
    summary="上传单张影像",
)
def upload_image(
    file: Annotated[UploadFile, File(description="DICOM 或 PNG/JPG")],
    form: Annotated[UploadForm, Form()],
    user: User = Depends(require_permission("image:upload")),
    db: Session = Depends(get_db),
) -> UploadItemResult:
    result = _ingest(db, file, form, user, set())
    if not result.success:
        # 单张上传时，业务失败用 400 明确表达，而不是 201 里塞错误
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=result.error)
    return result


@router.post("/batch-upload", response_model=BatchUploadOut, summary="批量上传影像")
def batch_upload(
    files: Annotated[list[UploadFile], File(description="同一次检查的多张影像")],
    form: Annotated[UploadForm, Form()],
    user: User = Depends(require_permission("image:upload")),
    db: Session = Depends(get_db),
) -> BatchUploadOut:
    seen: set[tuple[int, str, int]] = set()
    items: list[UploadItemResult] = []
    for upload in files:
        try:
            items.append(_ingest(db, upload, form, user, seen))
        except Exception as exc:  # noqa: BLE001 单张异常不应中断整批
            db.rollback()
            items.append(
                UploadItemResult(success=False, file_name=upload.filename or "unnamed", error=str(exc))
            )

    succeeded = sum(1 for i in items if i.success)
    skipped = sum(1 for i in items if i.skipped)
    return BatchUploadOut(
        total=len(items),
        succeeded=succeeded,
        failed=len(items) - succeeded - skipped,
        skipped=skipped,
        items=items,
    )


@router.get("", response_model=ImageListOut, summary="影像列表与组合检索")
def list_images(
    patient_no: str | None = Query(default=None, description="患者标识，模糊匹配"),
    patient_name: str | None = Query(default=None, description="患者姓名，模糊匹配"),
    study_no: str | None = Query(default=None, description="检查号，精确匹配"),
    view_position: str | None = Query(default=None, description="PA / AP"),
    quality_status: str | None = Query(default=None, description="pending / passed / rejected"),
    file_format: str | None = Query(default=None, description="dicom / png"),
    start_date: str | None = Query(default=None, description="检查日期起，含"),
    end_date: str | None = Query(default=None, description="检查日期止，含"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: User = Depends(require_permission("image:read")),
    db: Session = Depends(get_db),
) -> ImageListOut:
    stmt = (
        select(ImageRecord)
        .join(Study, ImageRecord.study_id == Study.id)
        .join(Patient, Study.patient_id == Patient.id)
    )
    count_stmt = (
        select(func.count(ImageRecord.id))
        .join(Study, ImageRecord.study_id == Study.id)
        .join(Patient, Study.patient_id == Patient.id)
    )

    conditions = []
    if patient_no:
        conditions.append(Patient.patient_no.like(f"%{patient_no}%"))
    if patient_name:
        conditions.append(Patient.name.like(f"%{patient_name}%"))
    if study_no:
        conditions.append(Study.study_no == study_no)
    if view_position:
        conditions.append(Study.view_position == view_position.upper())
    if quality_status:
        conditions.append(ImageRecord.quality_status == quality_status)
    if file_format:
        conditions.append(ImageRecord.file_format == file_format.lower())

    start = _parse_date(start_date)
    if start is not None:
        conditions.append(Study.study_date >= datetime(start.year, start.month, start.day))
    end = _parse_date(end_date)
    if end is not None:
        # 结束日期取次日零点做开区间，等价于"含当天最后一刻"且不依赖时刻精度
        conditions.append(Study.study_date < datetime(end.year, end.month, end.day) + timedelta(days=1))

    for cond in conditions:
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = db.scalar(count_stmt) or 0
    stmt = (
        stmt.options(joinedload(ImageRecord.study).joinedload(Study.patient))
        .order_by(ImageRecord.created_at.desc(), ImageRecord.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    )
    rows = db.scalars(stmt).unique().all()

    pages = (total + page_size - 1) // page_size if total else 0
    return ImageListOut(
        items=[_to_out(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


@router.get("/stats", response_model=ImageStatsOut, summary="影像统计")
def image_stats(
    user: User = Depends(require_permission("image:read")),
    db: Session = Depends(get_db),
) -> ImageStatsOut:
    def count_with(status_value: str | None = None, today: bool = False) -> int:
        stmt = select(func.count(ImageRecord.id))
        if status_value:
            stmt = stmt.where(ImageRecord.quality_status == status_value)
        if today:
            current = now()
            day_start = datetime(current.year, current.month, current.day)
            stmt = stmt.where(ImageRecord.created_at >= day_start)
        return db.scalar(stmt) or 0

    return ImageStatsOut(
        total=count_with(),
        pending=count_with("pending"),
        passed=count_with("passed"),
        rejected=count_with("rejected"),
        today_uploaded=count_with(today=True),
    )


def _load_image(db: Session, image_id: int) -> ImageRecord:
    record = db.scalar(
        select(ImageRecord)
        .options(joinedload(ImageRecord.study).joinedload(Study.patient))
        .where(ImageRecord.id == image_id)
    )
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="影像不存在")
    return record


@router.get("/{image_id}", response_model=ImageOut, summary="影像详情")
def get_image(
    image_id: int,
    user: User = Depends(require_permission("image:read")),
    db: Session = Depends(get_db),
) -> ImageOut:
    return _to_out(_load_image(db, image_id))


@router.get("/{image_id}/thumbnail", summary="缩略图（支持窗宽窗位与尺寸）")
def get_thumbnail(
    image_id: int,
    window_center: float | None = Query(default=None),
    window_width: float | None = Query(default=None),
    size: int = Query(default=256, ge=64, le=1024, description="长边像素，阅片台用 800"),
    user: User = Depends(require_permission("image:read")),
    db: Session = Depends(get_db),
) -> FileResponse:
    record = _load_image(db, image_id)
    source = _abs_path(record.file_path)
    if source is None or not source.exists():
        raise HTTPException(status_code=404, detail="影像文件缺失")

    default_size = size == 256
    no_window = window_center is None and window_width is None

    # 未指定窗参数、且要的就是默认尺寸时，直接返回预生成的缩略图，避免每次重算
    if no_window and default_size:
        cached = _abs_path(record.thumbnail_path)
        if cached is not None and cached.exists():
            return FileResponse(cached, media_type="image/png")

    # 缓存键要同时包含尺寸与窗参数，否则不同参数会互相覆盖
    wc = "default" if window_center is None else f"{window_center:g}"
    ww = "default" if window_width is None else f"{window_width:g}"
    target = settings.cache_dir / "thumbnails" / f"{record.id}_{size}_{wc}_{ww}.png"

    if not target.exists():
        try:
            imaging.save_preview(
                source,
                target,
                max_size=size,
                window_center=window_center,
                window_width=window_width,
            )
        except imaging.ImageSourceError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

    return FileResponse(target, media_type="image/png")


@router.get("/{image_id}/pixel", summary="原图流")
def get_pixel(
    image_id: int,
    user: User = Depends(require_permission("image:read")),
    db: Session = Depends(get_db),
) -> FileResponse:
    record = _load_image(db, image_id)
    source = _abs_path(record.file_path)
    if source is None or not source.exists():
        raise HTTPException(status_code=404, detail="影像文件缺失")

    media = "application/dicom" if record.file_format == "dicom" else "image/png"
    return FileResponse(source, media_type=media, filename=record.file_name)


@router.get("/{image_id}/pixels", summary="原始灰度像素（gzip int16，供前端本地调窗）")
def get_raw_pixels(
    image_id: int,
    user: User = Depends(require_permission("image:read")),
    db: Session = Depends(get_db),
) -> Response:
    """返回应用 Rescale 后、未加窗的原始灰度，int16 小端、gzip 压缩。

    元数据走响应头而不是 JSON 包裹：二进制体保持裸流，前端用
    DecompressionStream 解压后直接构 Int16Array，不需要中间解析层。

    与 /pixel 的分工：/pixel 给的是原始文件（DICOM 前端根本解不了），
    本接口给的是「解好、拍平、压缩」的灰度数组。落盘缓存一份，
    DICOM 解码不便宜（3000×3000 约一秒），同一影像第二次访问必须走缓存。
    """
    record = _load_image(db, image_id)
    source = _abs_path(record.file_path)
    if source is None or not source.exists():
        raise HTTPException(status_code=404, detail="影像文件缺失")

    cache_path = settings.cache_dir / "pixels" / f"{record.id}.bin.gz"
    meta_path = cache_path.with_suffix(".json")

    if cache_path.exists() and meta_path.exists():
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        payload = cache_path.read_bytes()
    else:
        try:
            array, meta = imaging.extract_gray16(source)
        except imaging.ImageSourceError as exc:
            raise HTTPException(status_code=422, detail=str(exc)) from exc

        import gzip

        payload = gzip.compress(array.tobytes(order="C"), compresslevel=6)
        cache_path.parent.mkdir(parents=True, exist_ok=True)
        cache_path.write_bytes(payload)
        meta_path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")

    headers = {
        "X-Image-Width": str(meta["width"]),
        "X-Image-Height": str(meta["height"]),
        "X-Image-Invert": "1" if meta.get("invert") else "0",
        "X-Default-Center": f"{meta['default_center']:.2f}",
        "X-Default-Width": f"{meta['default_width']:.2f}",
        "X-Data-Low": f"{meta.get('data_low', 0):.2f}",
        "X-Data-High": f"{meta.get('data_high', 1):.2f}",
        "Cache-Control": "private, max-age=86400",
    }
    return Response(content=payload, media_type="application/octet-stream", headers=headers)


@router.patch("/{image_id}/quality", response_model=ImageOut, summary="影像质量初检")
def update_quality(
    image_id: int,
    payload: QualityUpdate,
    user: User = Depends(require_permission("image:verify")),
    db: Session = Depends(get_db),
) -> ImageOut:
    record = _load_image(db, image_id)
    record.quality_status = payload.status
    record.quality_note = payload.note
    db.add(
        AuditLog(
            user_id=user.id,
            username=user.username,
            action="image_quality",
            target_type="image",
            target_id=record.id,
            detail={"status": payload.status, "note": payload.note},
        )
    )
    db.commit()
    db.refresh(record)
    return _to_out(record)


@router.delete("/{image_id}", summary="删除影像")
def delete_image(
    image_id: int,
    user: User = Depends(require_permission("image:delete")),
    db: Session = Depends(get_db),
) -> dict:
    record = _load_image(db, image_id)
    files = [record.file_path, record.thumbnail_path, record.cache_path]

    db.add(
        AuditLog(
            user_id=user.id,
            username=user.username,
            action="image_delete",
            target_type="image",
            target_id=record.id,
            detail={"file_name": record.file_name},
        )
    )
    db.delete(record)
    db.commit()

    # 库删成功后再清文件，失败不回滚，最多留孤儿文件
    for rel in files:
        path = _abs_path(rel)
        if path is not None:
            path.unlink(missing_ok=True)

    return {"message": "影像已删除", "id": image_id}
