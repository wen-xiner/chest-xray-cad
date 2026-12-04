"""报告草稿生成。

方案要求：系统依据分析结果按模板生成报告草稿，包含影像所见、病灶提示、
建议三部分，其中病灶提示由模型输出自动填充，另两部分由医师撰写或修改。

因此这里的定位是"给医师一份可改的初稿"，不是替医师下结论：
- 病灶提示严格照抄模型输出，不加工、不夸大
- 影像所见给科室常用正常描述模板，医师按实际改
- 建议按病灶风险等级给分流建议

草稿一律带 is_ai_draft 标记，审核时能看出哪些内容来自模型。
"""

from __future__ import annotations

from dataclasses import dataclass

from app.core.labels import zh_name

# 需要进一步影像学检查的类别：肿块、结节、气胸
HIGH_RISK_CODES = frozenset({"Mass", "Nodule", "Pneumothorax"})
# 需要结合临床或复查的类别
MODERATE_CODES = frozenset(
    {"Effusion", "Consolidation", "Infiltration", "Atelectasis", "Pneumonia", "Edema"}
)

NORMAL_FINDINGS = (
    "双肺野透亮度正常，未见明确实变影；肺纹理走行自然，未见明显增粗紊乱；"
    "心影大小、形态未见明显异常；双侧膈面光滑，肋膈角锐利。"
)

AI_DISCLAIMER = "以上为计算机辅助提示，仅供阅片参考，最终诊断以医师判读为准。"


@dataclass
class ReportDraft:
    findings: str
    impression: str
    suggestion: str
    is_ai_draft: bool = True


@dataclass
class LesionInput:
    """生成草稿所需的最小病灶信息，避免与 ORM 实体耦合。"""

    label_code: str
    label_name: str | None = None
    confidence: float = 0.0


def _name_of(lesion: LesionInput) -> str:
    return lesion.label_name or zh_name(lesion.label_code)


def build_impression(lesions: list[LesionInput], has_finding: bool) -> str:
    """病灶提示：按置信度降序罗列，不隐藏低置信度项。"""
    if not has_finding or not lesions:
        return f"计算机辅助分析未见明确异常提示。{AI_DISCLAIMER}"

    ranked = sorted(lesions, key=lambda item: item.confidence, reverse=True)
    items = "、".join(f"{_name_of(item)}（置信度 {item.confidence:.2f}）" for item in ranked)
    return f"计算机辅助分析提示：{items}。{AI_DISCLAIMER}"


def build_suggestion(lesions: list[LesionInput], has_finding: bool) -> str:
    """建议：按病灶风险等级分流，避免所有报告都给同一句话。"""
    if not has_finding or not lesions:
        return "未见明确异常，建议结合临床按常规随访。"

    codes = {item.label_code for item in lesions}
    if codes & HIGH_RISK_CODES:
        return (
            "提示存在需关注的病灶，建议进一步行胸部 CT 检查，"
            "以明确病变性质、范围及与周围结构的关系。"
        )
    if codes & MODERATE_CODES:
        return (
            "建议结合临床症状、实验室检查及既往影像对比观察，"
            "必要时复查或行胸部 CT 进一步评估。"
        )
    return "建议结合临床资料综合判断，必要时随访复查。"


def build_draft(lesions: list[LesionInput], has_finding: bool) -> ReportDraft:
    """组装草稿。

    影像所见只给正常模板；一旦模型提示阳性，改为一句中性描述并提示医师补充，
    避免把"未见异常"和阳性结论同时写进报告里造成自相矛盾。
    """
    if has_finding and lesions:
        findings = "双肺野可见异常密度影（详见病灶提示）。请结合原始影像补充具体部位、形态与边界描述。"
    else:
        findings = NORMAL_FINDINGS

    return ReportDraft(
        findings=findings,
        impression=build_impression(lesions, has_finding),
        suggestion=build_suggestion(lesions, has_finding),
    )
