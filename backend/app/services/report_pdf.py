"""诊断报告 PDF 导出。

中文字体用 reportlab 自带的 STSong-Light CID 字体：不需要外挂 ttf，
在 Windows / Linux 上行为一致，PDF 里内嵌字体引用，不依赖阅读器本地字体。

注意 wordWrap='CJK'：中文没有空格，用默认的按空格断词会导致整段溢出不换行。
"""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

from reportlab.lib import colors
from reportlab.lib.enums import TA_CENTER
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.platypus import (
    Paragraph,
    SimpleDocTemplate,
    Spacer,
    Table,
    TableStyle,
)

FONT_NAME = "STSong-Light"
_FONT_READY = False

EMPTY_PLACEHOLDER = "（未填写）"
DISCLAIMER = (
    "本报告由计算机辅助分析系统生成草稿，仅供科研与教学使用，"
    "不作为临床诊断依据；最终诊断意见由医师判断并承担责任。"
)


def _ensure_font() -> None:
    global _FONT_READY
    if _FONT_READY:
        return
    pdfmetrics.registerFont(UnicodeCIDFont(FONT_NAME))
    _FONT_READY = True


def _styles() -> dict[str, ParagraphStyle]:
    _ensure_font()
    return {
        "title": ParagraphStyle(
            "title", fontName=FONT_NAME, fontSize=18, leading=26,
            alignment=TA_CENTER, spaceAfter=4, wordWrap="CJK",
        ),
        "subtitle": ParagraphStyle(
            "subtitle", fontName=FONT_NAME, fontSize=10, leading=16,
            alignment=TA_CENTER, textColor=colors.HexColor("#666666"),
            spaceAfter=14, wordWrap="CJK",
        ),
        "heading": ParagraphStyle(
            "heading", fontName=FONT_NAME, fontSize=12, leading=20,
            spaceBefore=12, spaceAfter=6, wordWrap="CJK",
            textColor=colors.HexColor("#1f2329"),
        ),
        "body": ParagraphStyle(
            "body", fontName=FONT_NAME, fontSize=10.5, leading=18, wordWrap="CJK",
        ),
        "muted": ParagraphStyle(
            "muted", fontName=FONT_NAME, fontSize=9, leading=15,
            textColor=colors.HexColor("#6b7280"), wordWrap="CJK",
        ),
    }


def _text(value: str | None) -> str:
    cleaned = (value or "").strip()
    return cleaned if cleaned else EMPTY_PLACEHOLDER


def _patient_table(meta: dict[str, str]) -> Table:
    _ensure_font()
    style = ParagraphStyle("cell", fontName=FONT_NAME, fontSize=9.5, leading=15, wordWrap="CJK")
    data = [
        [
            Paragraph("患者姓名", style), Paragraph(_text(meta.get('patient_name')), style),
            Paragraph("患者标识", style), Paragraph(_text(meta.get('patient_no')), style),
        ],
        [
            Paragraph("性别", style), Paragraph(_text(meta.get('gender')), style),
            Paragraph("检查号", style), Paragraph(_text(meta.get('study_no')), style),
        ],
        [
            Paragraph("检查日期", style), Paragraph(_text(meta.get('study_date')), style),
            Paragraph("体位", style), Paragraph(_text(meta.get('view_position')), style),
        ],
        [
            Paragraph("报告编号", style), Paragraph(_text(meta.get('report_no')), style),
            Paragraph("报告状态", style), Paragraph(_text(meta.get('status_label')), style),
        ],
    ]
    table = Table(data, colWidths=[24 * mm, 54 * mm, 24 * mm, 54 * mm])
    table.setStyle(
        TableStyle(
            [
                ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#d0d5dd")),
                ("BACKGROUND", (0, 0), (0, -1), colors.HexColor("#f5f6f8")),
                ("BACKGROUND", (2, 0), (2, -1), colors.HexColor("#f5f6f8")),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (0, 0), (-1, -1), 6),
            ]
        )
    )
    return table


def render_report_pdf(
    output_path: str | Path,
    *,
    report_no: str,
    meta: dict[str, str],
    findings: str | None,
    impression: str | None,
    suggestion: str | None,
    author_name: str | None,
    reviewer_name: str | None,
    status_label: str,
    created_at: datetime,
    signed_at: datetime | None = None,
) -> Path:
    output_path = Path(output_path)
    output_path.parent.mkdir(parents=True, exist_ok=True)

    styles = _styles()
    meta = {**meta, "report_no": report_no, "status_label": status_label}

    doc = SimpleDocTemplate(
        str(output_path),
        pagesize=A4,
        leftMargin=20 * mm,
        rightMargin=20 * mm,
        topMargin=18 * mm,
        bottomMargin=18 * mm,
        title=f"胸部X线辅助诊断报告 {report_no}",
    )

    meta_lines = [f"报告编号：{report_no}", f"生成时间：{created_at:%Y-%m-%d %H:%M}"]
    if signed_at is not None:
        meta_lines.append(f"签发时间：{signed_at:%Y-%m-%d %H:%M}")

    story: list = [
        Paragraph("胸部 X 线辅助诊断报告", styles["title"]),
        Paragraph("　".join(meta_lines), styles["subtitle"]),
        _patient_table(meta),
        Spacer(1, 10),
        Paragraph("一、影像所见", styles["heading"]),
        Paragraph(_text(findings), styles["body"]),
        Paragraph("二、病灶提示", styles["heading"]),
        Paragraph(_text(impression), styles["body"]),
        Paragraph("三、建议", styles["heading"]),
        Paragraph(_text(suggestion), styles["body"]),
        Spacer(1, 16),
        Paragraph(
            f"报告医师：{_text(author_name)}　　审核医师：{_text(reviewer_name)}",
            styles["body"],
        ),
        Spacer(1, 20),
        Paragraph(DISCLAIMER, styles["muted"]),
    ]

    doc.build(story)
    return output_path
