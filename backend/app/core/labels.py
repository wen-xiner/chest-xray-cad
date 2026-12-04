"""胸片病理标签体系。

全系统唯一的一份标签定义：影像入库、模型推理、结果展示、报告草稿
都从这里取，避免各处硬编码字符串导致对不上。

两个容易踩的坑，已在数据核对时确认过：
1. ChestX-ray14 的标签表用的是 Infiltration，而它提供的边界框文件用的是
   Infiltrate，两边不一致；这里统一以标签表为准，别名为 Infiltrate。
2. Pleural_Thickening 带下划线，不是 Pleural Thickening。
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class LabelDef:
    code: str
    name_en: str
    name_zh: str
    has_bbox: bool = False
    aliases: tuple[str, ...] = ()

    def matches(self, text: str) -> bool:
        target = text.strip().lower().replace(" ", "_")
        return target == self.code.lower() or target in {a.lower() for a in self.aliases}


# 顺序与 ChestX-ray14 的 14 类一致，has_bbox 对应官方提供的 984 个边界框覆盖的 8 类
LABELS: tuple[LabelDef, ...] = (
    LabelDef("Atelectasis", "Atelectasis", "肺不张", True),
    LabelDef("Cardiomegaly", "Cardiomegaly", "心脏扩大", True),
    LabelDef("Effusion", "Effusion", "胸腔积液", True),
    LabelDef("Infiltration", "Infiltration", "浸润", True, aliases=("Infiltrate",)),
    LabelDef("Mass", "Mass", "肿块", True),
    LabelDef("Nodule", "Nodule", "结节", True),
    LabelDef("Pneumonia", "Pneumonia", "肺炎", True),
    LabelDef("Pneumothorax", "Pneumothorax", "气胸", True),
    LabelDef("Consolidation", "Consolidation", "实变", False),
    LabelDef("Edema", "Edema", "水肿", False),
    LabelDef("Emphysema", "Emphysema", "肺气肿", False),
    LabelDef("Fibrosis", "Fibrosis", "纤维化", False),
    LabelDef("Pleural_Thickening", "Pleural Thickening", "胸膜增厚", False),
    LabelDef("Hernia", "Hernia", "疝", False),
)

LABEL_CODES: tuple[str, ...] = tuple(label.code for label in LABELS)
LABEL_BY_CODE: dict[str, LabelDef] = {label.code: label for label in LABELS}
BBOX_LABEL_CODES: tuple[str, ...] = tuple(label.code for label in LABELS if label.has_bbox)

# 方案里单列指标的五个重点类别
FOCUS_LABEL_CODES: tuple[str, ...] = (
    "Effusion",
    "Infiltration",
    "Atelectasis",
    "Cardiomegaly",
    "Mass",
)

NO_FINDING = "No Finding"


def normalize_label(text: str) -> str | None:
    """把数据集里的各种写法归一到本系统的 code，认不出时返回 None。"""
    if not text or not text.strip():
        return None
    if text.strip().lower() == NO_FINDING.lower():
        return NO_FINDING
    for label in LABELS:
        if label.matches(text):
            return label.code
    return None


def zh_name(code: str) -> str:
    label = LABEL_BY_CODE.get(code)
    return label.name_zh if label else code
