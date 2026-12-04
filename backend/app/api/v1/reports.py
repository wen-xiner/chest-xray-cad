"""诊断报告接口。

状态机（四态）：
    draft ──提交──▶ pending ──签发──▶ signed
                       └──驳回──▶ rejected ──编辑后自动回 draft──▶ 可再次提交

每次流转都写 report_logs，满足方案里"每一次报告修改都记录操作人与时间"的要求。
审核环节默认要求双签（审核医师不能是报告医师本人），与影像科实际流程一致。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import FileResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session, joinedload

from app.api.deps import require_permission
from app.core.config import settings
from app.db.session import get_db
from app.models.analysis import AnalysisResult, Lesion
from app.models.patient import ImageRecord, Patient, Study
from app.models.report import (
    REPORT_STATUS_DRAFT,
    REPORT_STATUS_PENDING,
    REPORT_STATUS_REJECTED,
    REPORT_STATUS_SIGNED,
    Report,
    ReportLog,
)
from app.models.user import User
from app.schemas.report import (
    ReportCreateRequest,
    ReportDetailOut,
    ReportListOut,
    ReportLogOut,
    ReportOut,
    ReportRejectRequest,
    ReportUpdateRequest,
)
from app.services import report_builder, report_pdf

router = APIRouter(prefix="/reports", tags=["诊断报告"])

STATUS_LABELS = {
    REPORT_STATUS_DRAFT: "草稿",
    REPORT_STATUS_PENDING: "待审核",
    REPORT_STATUS_REJECTED: "已驳回",
    REPORT_STATUS_SIGNED: "已签发",
}

EDITABLE_STATUSES = (REPORT_STATUS_DRAFT, REPORT_STATUS_REJECTED)
REPORT_PDF_DIR = "reports"


# ---------------------------------------------------------------- 辅助


def _next_report_no(db: Session) -> str:
    """生成 RPT-YYYYMMDD-0001 形式的编号。

    取当天已有的最大序号 +1，而不是 count(*)：报告被删除后 count 会回退，
    导致重新分配到一个仍然存在的编号并撞唯一约束。
    编号定宽，字符串排序等价于数值排序。

    单实例下够用；多实例并发理论上仍可能撞号，report_no 上的唯一约束会拦下来，
    届时应改为数据库序列。
    """
    today = datetime.now().strftime("%Y%m%d")
    prefix = f"RPT-{today}-"
    last = db.scalar(
        select(Report.report_no)
        .where(Report.report_no.like(f"{prefix}%"))
        .order_by(Report.report_no.desc())
        .limit(1)
    )
    if not last:
        return f"{prefix}0001"
    try:
        seq = int(last.rsplit("-", 1)[1]) + 1
    except (IndexError, ValueError):
        seq = 1
    return f"{prefix}{seq:04d}"


def _load_report(db: Session, report_id: int) -> Report:
    report = db.scalar(
        select(Report)
        .options(
            joinedload(Report.logs),
            joinedload(Report.author),
            joinedload(Report.reviewer),
            joinedload(Report.study).joinedload(Study.patient),
        )
        .where(Report.id == report_id)
    )
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="报告不存在")
    return report


def _to_out(report: Report) -> ReportOut:
    study = report.study
    patient = study.patient if study else None
    return ReportOut(
        id=report.id,
        report_no=report.report_no,
        image_id=report.image_id,
        study_id=report.study_id,
        result_id=report.result_id,
        status=report.status,
        status_label=STATUS_LABELS.get(report.status, report.status),
        version=report.version,
        patient_name=patient.name if patient else None,
        patient_no=patient.patient_no if patient else None,
        # 检查号优先申请号，StudyInstanceUID 太长不适合展示
        study_no=((study.accession_no or study.study_no) if study else None),
        findings=report.findings,
        impression=report.impression,
        suggestion=report.suggestion,
        is_ai_draft=report.is_ai_draft,
        author_id=report.author_id,
        author_name=report.author.real_name if report.author else None,
        reviewer_id=report.reviewer_id,
        reviewer_name=report.reviewer.real_name if report.reviewer else None,
        review_comment=report.review_comment,
        submitted_at=report.submitted_at,
        reviewed_at=report.reviewed_at,
        signed_at=report.signed_at,
        created_at=report.created_at,
        updated_at=report.updated_at,
        pdf_url=(
            f"{settings.api_v1_prefix}/reports/{report.id}/pdf" if report.pdf_path else None
        ),
    )


def _log(
    db: Session,
    report: Report,
    action: str,
    operator: User,
    from_status: str | None = None,
    to_status: str | None = None,
    comment: str | None = None,
) -> None:
    db.add(
        ReportLog(
            report_id=report.id,
            action=action,
            from_status=from_status,
            to_status=to_status,
            operator_id=operator.id,
            comment=comment,
        )
    )


def _build_draft_from_result(db: Session, image_id: int, result_id: int | None):
    """取分析结果生成草稿。

    优先用指定的 result_id，其次取该影像最新一次结果；
    都没有时返回 None，由调用方走"无结果"分支。
    """
    if result_id is not None:
        result = db.get(AnalysisResult, result_id)
        if result is None:
            raise HTTPException(status_code=404, detail="分析结果不存在")
        if result.image_id != image_id:
            raise HTTPException(status_code=400, detail="分析结果与影像不匹配")
    else:
        result = db.scalar(
            select(AnalysisResult)
            .where(AnalysisResult.image_id == image_id)
            .order_by(AnalysisResult.id.desc())
            .limit(1)
        )

    if result is None:
        # 没有分析结果时仍给一份正常模板草稿，医师可以直接在此基础上改写，
        # 而不是面对一份全空白的报告
        return None, report_builder.build_draft([], False)

    lesions = db.scalars(select(Lesion).where(Lesion.result_id == result.id)).all()
    inputs = [
        report_builder.LesionInput(
            label_code=item.label_code, label_name=item.label_name, confidence=item.confidence
        )
        for item in lesions
    ]
    draft = report_builder.build_draft(inputs, result.has_finding)
    return result, draft


# ---------------------------------------------------------------- 接口


@router.post("", response_model=ReportOut, status_code=status.HTTP_201_CREATED, summary="创建报告草稿")
def create_report(
    payload: ReportCreateRequest,
    user: User = Depends(require_permission("report:create")),
    db: Session = Depends(get_db),
) -> ReportOut:
    image = db.get(ImageRecord, payload.image_id)
    if image is None:
        raise HTTPException(status_code=404, detail="影像不存在")

    # 同一影像已有未签发报告时不再重复建，避免出一堆草稿
    existing = db.scalar(
        select(Report).where(
            Report.image_id == payload.image_id,
            Report.status.in_((REPORT_STATUS_DRAFT, REPORT_STATUS_PENDING, REPORT_STATUS_REJECTED)),
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"该影像已有未签发报告（{existing.report_no}，{STATUS_LABELS.get(existing.status)}）",
        )

    result, draft = _build_draft_from_result(db, payload.image_id, payload.result_id)

    report = Report(
        report_no=_next_report_no(db),
        image_id=image.id,
        study_id=image.study_id,
        result_id=result.id if result else None,
        status=REPORT_STATUS_DRAFT,
        version=1,
        findings=payload.findings if payload.findings is not None else (draft.findings if draft else ""),
        impression=payload.impression
        if payload.impression is not None
        else (draft.impression if draft else ""),
        suggestion=payload.suggestion
        if payload.suggestion is not None
        else (draft.suggestion if draft else ""),
        # 只有真正由分析结果生成时才标记 AI 草稿，正常模板不算
        is_ai_draft=result is not None,
        author_id=user.id,
    )
    db.add(report)
    db.flush()
    _log(db, report, "create", user, to_status=REPORT_STATUS_DRAFT)
    db.commit()
    db.refresh(report)
    return _to_out(report)


@router.get("", response_model=ReportListOut, summary="报告列表")
def list_reports(
    status_filter: str | None = Query(default=None, alias="status"),
    image_id: int | None = Query(default=None),
    author_id: int | None = Query(default=None),
    patient_no: str | None = Query(default=None, description="患者标识，模糊匹配"),
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=20, ge=1, le=100),
    user: User = Depends(require_permission("report:read")),
    db: Session = Depends(get_db),
) -> ReportListOut:
    stmt = select(Report).options(
        joinedload(Report.author),
        joinedload(Report.reviewer),
        # 一次带出患者，避免列表逐条回查
        joinedload(Report.study).joinedload(Study.patient),
    )
    count_stmt = select(func.count(Report.id))

    conditions = []
    if status_filter:
        conditions.append(Report.status == status_filter)
    if image_id is not None:
        conditions.append(Report.image_id == image_id)
    if author_id is not None:
        conditions.append(Report.author_id == author_id)
    if patient_no:
        # 患者号在 patients 表上，走子查询拿影像 ID，避免主查询再串三层 join
        sub = (
            select(ImageRecord.id)
            .join(Study, ImageRecord.study_id == Study.id)
            .join(Patient, Study.patient_id == Patient.id)
            .where(Patient.patient_no.like(f"%{patient_no}%"))
        )
        conditions.append(Report.image_id.in_(sub))

    for cond in conditions:
        stmt = stmt.where(cond)
        count_stmt = count_stmt.where(cond)

    total = db.scalar(count_stmt) or 0
    rows = db.scalars(
        stmt.order_by(Report.id.desc()).offset((page - 1) * page_size).limit(page_size)
    ).unique().all()

    pages = (total + page_size - 1) // page_size if total else 0
    return ReportListOut(
        items=[_to_out(r) for r in rows],
        total=total,
        page=page,
        page_size=page_size,
        pages=pages,
    )


@router.get("/{report_id}", response_model=ReportDetailOut, summary="报告详情（含流转日志）")
def get_report(
    report_id: int,
    user: User = Depends(require_permission("report:read")),
    db: Session = Depends(get_db),
) -> ReportDetailOut:
    report = _load_report(db, report_id)
    detail = ReportDetailOut(**_to_out(report).model_dump())
    detail.logs = [
        ReportLogOut.model_validate(item) for item in sorted(report.logs, key=lambda x: x.id)
    ]
    return detail


@router.put("/{report_id}", response_model=ReportOut, summary="编辑报告内容")
def update_report(
    report_id: int,
    payload: ReportUpdateRequest,
    user: User = Depends(require_permission("report:edit")),
    db: Session = Depends(get_db),
) -> ReportOut:
    report = _load_report(db, report_id)

    if report.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"报告处于{STATUS_LABELS.get(report.status)}状态，不可编辑",
        )

    changed = []
    for field in ("findings", "impression", "suggestion"):
        value = getattr(payload, field)
        if value is not None and value != getattr(report, field):
            setattr(report, field, value)
            changed.append(field)

    if not changed:
        return _to_out(report)

    from_status = report.status
    # 驳回后修改视为已按意见返工，自动退回草稿，避免卡在驳回态无法提交
    if report.status == REPORT_STATUS_REJECTED:
        report.status = REPORT_STATUS_DRAFT

    _log(
        db,
        report,
        "edit",
        user,
        from_status=from_status,
        to_status=report.status,
        comment=f"修改字段：{', '.join(changed)}",
    )
    db.commit()
    db.refresh(report)
    return _to_out(report)


@router.post("/{report_id}/submit", response_model=ReportOut, summary="提交审核")
def submit_report(
    report_id: int,
    user: User = Depends(require_permission("report:submit")),
    db: Session = Depends(get_db),
) -> ReportOut:
    report = _load_report(db, report_id)

    if report.status not in EDITABLE_STATUSES:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"报告处于{STATUS_LABELS.get(report.status)}状态，不可提交",
        )
    if not (report.findings or "").strip() or not (report.impression or "").strip():
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="影像所见与病灶提示不能为空，请补全后再提交",
        )

    from_status = report.status
    report.status = REPORT_STATUS_PENDING
    report.submitted_at = datetime.now()
    report.version += 1
    report.review_comment = None

    _log(db, report, "submit", user, from_status=from_status, to_status=REPORT_STATUS_PENDING)
    db.commit()
    db.refresh(report)
    return _to_out(report)


@router.post("/{report_id}/sign", response_model=ReportOut, summary="审核签发")
def sign_report(
    report_id: int,
    user: User = Depends(require_permission("report:sign")),
    db: Session = Depends(get_db),
) -> ReportOut:
    report = _load_report(db, report_id)

    if report.status != REPORT_STATUS_PENDING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"只有待审核的报告可以签发，当前为{STATUS_LABELS.get(report.status)}",
        )
    if settings.enforce_double_sign and report.author_id == user.id:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="双签要求：审核医师不能是报告医师本人",
        )

    report.status = REPORT_STATUS_SIGNED
    report.reviewer_id = user.id
    report.reviewed_at = datetime.now()
    report.signed_at = datetime.now()

    _log(db, report, "sign", user, from_status=REPORT_STATUS_PENDING, to_status=REPORT_STATUS_SIGNED)
    db.commit()
    db.refresh(report)
    return _to_out(report)


@router.post("/{report_id}/reject", response_model=ReportOut, summary="驳回报告")
def reject_report(
    report_id: int,
    payload: ReportRejectRequest,
    user: User = Depends(require_permission("report:review")),
    db: Session = Depends(get_db),
) -> ReportOut:
    report = _load_report(db, report_id)

    if report.status != REPORT_STATUS_PENDING:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"只有待审核的报告可以驳回，当前为{STATUS_LABELS.get(report.status)}",
        )

    report.status = REPORT_STATUS_REJECTED
    report.reviewer_id = user.id
    report.reviewed_at = datetime.now()
    report.review_comment = payload.comment

    _log(
        db,
        report,
        "reject",
        user,
        from_status=REPORT_STATUS_PENDING,
        to_status=REPORT_STATUS_REJECTED,
        comment=payload.comment,
    )
    db.commit()
    db.refresh(report)
    return _to_out(report)


@router.get("/{report_id}/pdf", summary="导出 PDF")
def export_report_pdf(
    report_id: int,
    user: User = Depends(require_permission("report:export")),
    db: Session = Depends(get_db),
) -> FileResponse:
    report = _load_report(db, report_id)
    study = db.get(Study, report.study_id) if report.study_id else None
    patient = study.patient if study else None

    target = settings.storage_root / REPORT_PDF_DIR / f"{report.report_no}.pdf"

    meta = {
        "patient_name": patient.name if patient else None,
        "patient_no": patient.patient_no if patient else None,
        "gender": patient.gender if patient else None,
        # 检查号优先用申请号（AccessionNumber）：它是给人看的院内编号，
        # StudyInstanceUID 是内部唯一标识，长度几十位，打在报告上既难读又占行
        "study_no": ((study.accession_no or study.study_no) if study else None),
        "study_date": study.study_date.strftime("%Y-%m-%d") if study and study.study_date else None,
        "view_position": study.view_position if study else None,
    }

    try:
        report_pdf.render_report_pdf(
            target,
            report_no=report.report_no,
            meta={k: (v or "") for k, v in meta.items()},
            findings=report.findings,
            impression=report.impression,
            suggestion=report.suggestion,
            author_name=report.author.real_name if report.author else None,
            reviewer_name=report.reviewer.real_name if report.reviewer else None,
            status_label=STATUS_LABELS.get(report.status, report.status),
            created_at=report.created_at,
            signed_at=report.signed_at,
        )
    except Exception as exc:  # noqa: BLE001 PDF 渲染失败要给出明确原因
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR, detail=f"PDF 生成失败：{exc}"
        ) from exc

    # 只有已签发的报告才登记为归档文件并留痕；草稿导出属于预览，不写库
    if report.status == REPORT_STATUS_SIGNED:
        relative = f"{REPORT_PDF_DIR}/{target.name}"
        if report.pdf_path != relative:
            report.pdf_path = relative
            _log(db, report, "export", user, comment="导出归档 PDF")
            db.commit()

    return FileResponse(
        target,
        media_type="application/pdf",
        filename=f"{report.report_no}.pdf",
    )
