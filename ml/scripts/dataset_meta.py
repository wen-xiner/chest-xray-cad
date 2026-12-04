"""ChestX-ray14 清单读取、标签解析与患者级划分。

设计取向：这一层只依赖标准库 + backend 的标签定义，不引入 pandas、torch。
理由是数据管线的正确性（标签归一、划分不泄漏、类别分布）与算力无关，
在没有 GPU、没有训练依赖的机器上就应该能全量验证一遍；
等上了训练机，同一份代码直接复用，不必重写。

标签顺序与别名统一从 backend/app/core/labels.py 取，这里不复制一份：
全系统只有一份标签定义，避免训练侧和业务侧对不上。

两个已在数据核对阶段确认过的坑，本模块负责吸收掉：
1. Data_Entry 写 Infiltration，BBox 文件写 Infiltrate，不做别名会丢 123 条框标注。
2. Pleural_Thickening 带下划线，不是 PleuralThickening。
"""

from __future__ import annotations

import csv
import hashlib
import json
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np

# ---- 路径引导：让 ml 脚本能复用 backend 里的唯二真相 ----
REPO_ROOT = Path(__file__).resolve().parents[2]
BACKEND_ROOT = REPO_ROOT / "backend"
ML_ROOT = REPO_ROOT / "ml"
DATASET_DIR = ML_ROOT / "datasets"

if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.labels import (  # noqa: E402  (必须在 sys.path 注入之后)
    LABEL_CODES,
    NO_FINDING,
    normalize_label,
)

DATA_ENTRY_FILE = DATASET_DIR / "Data_Entry_2017_v2020.csv"
BBOX_FILE = DATASET_DIR / "BBox_List_2017.csv"
TRAIN_VAL_LIST = DATASET_DIR / "train_val_list.txt"
TEST_LIST = DATASET_DIR / "test_list.txt"
PATIENT_SPLIT_FILE = DATASET_DIR / "patient_splits.json"


# ---------------------------------------------------------------- 数据结构


@dataclass(frozen=True)
class ImageEntry:
    """一行标注表。labels 是归一后的类码集合，正常片为空集。"""

    image_index: str
    patient_id: int
    labels: frozenset[str]
    view: str
    age: int | None
    gender: str | None
    width: int | None
    height: int | None

    @property
    def is_normal(self) -> bool:
        """注意：正常片在 14 维多标签里是「全 0」，不是第 15 个类。

        No Finding 是「没有任何发现」的标注方式，若当成独立类别参与 sigmoid，
        模型会学到一个与其余 14 类互斥的伪类别，指标和推理都会错。
        """
        return not self.labels

    def vector(self) -> tuple[int, ...]:
        return tuple(1 if code in self.labels else 0 for code in LABEL_CODES)


@dataclass(frozen=True)
class BBox:
    """一个边界框，坐标是原图像素值（不是归一化值）。"""

    label: str
    x: float
    y: float
    w: float
    h: float


@dataclass
class LoadReport:
    """读取过程中的异常统计，用于把「静默丢数据」变成可检查的数字。"""

    total: int = 0
    unknown_labels: dict[str, int] = field(default_factory=lambda: defaultdict(int))
    normal_count: int = 0

    @property
    def has_problem(self) -> bool:
        return bool(self.unknown_labels)


# ---------------------------------------------------------------- 读取


def parse_findings(text: str) -> tuple[frozenset[str], tuple[str, ...]]:
    """把 "Cardiomegaly|Emphysema" 解析成类码集合。

    返回 (归一后的类码, 无法识别的原始标签)。
    无法识别的标签不静默丢弃，要回传给调用方计数 —— 数据集升级或标签表
    写错字时，丢数据是最难发现的那类 bug。
    """
    codes: set[str] = set()
    unknown: list[str] = []
    for raw in text.split("|"):
        token = raw.strip()
        if not token:
            continue
        if token.lower() == NO_FINDING.lower():
            continue  # 正常片不产生正例
        code = normalize_label(token)
        if code is None or code == NO_FINDING:
            unknown.append(token)
        else:
            codes.add(code)
    return frozenset(codes), tuple(unknown)


def _to_int(value: str) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def load_entries(path: Path | None = None, report: LoadReport | None = None) -> list[ImageEntry]:
    """读取 Data_Entry 表。

    用位置索引而不是 DictReader：表头把 "OriginalImage[Width,Height]" 写成
    一个名字，实际数据是两个数字列，DictReader 会把宽高塞进 None 键里。
    """
    path = path or DATA_ENTRY_FILE
    report = report if report is not None else LoadReport()
    entries: list[ImageEntry] = []

    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        next(reader)  # 表头
        for row in reader:
            if not row or not row[0].strip():
                continue
            labels, unknown = parse_findings(row[1])
            for token in unknown:
                report.unknown_labels[token] += 1
            entry = ImageEntry(
                image_index=row[0].strip(),
                patient_id=int(row[3]),
                labels=labels,
                view=row[6].strip() if len(row) > 6 else "",
                age=_to_int(row[4]) if len(row) > 4 else None,
                gender=row[5].strip() if len(row) > 5 else None,
                width=_to_int(row[7]) if len(row) > 7 else None,
                height=_to_int(row[8]) if len(row) > 8 else None,
            )
            if entry.is_normal:
                report.normal_count += 1
            entries.append(entry)

    report.total = len(entries)
    return entries


def load_bboxes(path: Path | None = None) -> dict[str, list[BBox]]:
    """读取边界框标注，键是影像文件名。

    BBox 文件的数据行是 image,label,x,y,w,h 六列（表头多出三个空列），
    所以按位置读；label 走 normalize_label，Infiltrate 会归一成 Infiltration。
    """
    path = path or BBOX_FILE
    result: dict[str, list[BBox]] = defaultdict(list)

    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        next(reader)
        for row in reader:
            if len(row) < 6 or not row[0].strip():
                continue
            code = normalize_label(row[1])
            if code is None or code == NO_FINDING:
                continue
            result[row[0].strip()].append(
                BBox(code, float(row[2]), float(row[3]), float(row[4]), float(row[5]))
            )
    return dict(result)


def load_image_list(path: Path) -> list[str]:
    return [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------------------------------------------------------------- 划分


def split_patients(
    entries: list[ImageEntry],
    val_ratio: float = 0.1,
    seed: int = 42,
    min_per_label: int = 5,
) -> tuple[dict[int, str], list[int]]:
    """患者级随机划分 + 稀有类保底，返回 (patient_id -> split, 被保底搬动的患者)。

    硬约束：同一患者的所有影像必须落在同一侧。ChestX-ray14 里同一患者常有
    多张不同时期的胸片，按影像随机切会让验证集混进训练时见过的患者，
    指标虚高；这是这个数据集上最常见的复现失真来源。

    为什么不做精细分层：试过按「患者出现过的标签组合」分层，14 类组合出
    1192 种画像、其中 942 种不足 5 名患者，每组哪怕只切 1 名患者，累积
    下来也会把验证集撑到 14%+，而配置写的是 10% —— 比例失控比不严格分层
    更麻烦，论文里也没法解释。改成下面两步，简单且可控：

    1. 全部患者按 seed 打乱，依次放进验证集直到影像数贴近目标比例；
    2. 检查每一类的正例数，不足 min_per_label 的从训练集按影像数从少到多
       搬患者补上（Hernia 全库 227 例，随机切分偶发不足时这一步兜底）。

    第 2 步搬动的患者会回传并写进清单 meta，方便复核划分怎么来的。
    """
    if not 0.0 < val_ratio < 1.0:
        raise ValueError(f"val_ratio 必须在 (0,1) 之间，收到 {val_ratio}")

    patient_images: dict[int, list[str]] = defaultdict(list)
    patient_labels: dict[int, set[str]] = defaultdict(set)
    for entry in entries:
        patient_images[entry.patient_id].append(entry.image_index)
        patient_labels[entry.patient_id].update(entry.labels)

    patients = sorted(patient_images)
    total_images = len(entries)
    target = total_images * val_ratio

    rng = np.random.default_rng(seed)
    order = rng.permutation(len(patients))

    assignment: dict[int, str] = {pid: "train" for pid in patients}
    val_images = 0
    for idx in order:
        patient_id = patients[idx]
        count = len(patient_images[patient_id])
        # 允许单个患者略微超出目标，但不再往上加，避免最后一步冲高比例
        if val_images + count > target and val_images > 0:
            continue
        assignment[patient_id] = "val"
        val_images += count
        if val_images >= target * 0.98:
            break

    # ---- 稀有类保底 ----
    moved: list[int] = []

    def val_label_counts() -> dict[str, int]:
        counts = {code: 0 for code in LABEL_CODES}
        for patient_id, split in assignment.items():
            if split != "val":
                continue
            for code in patient_labels[patient_id]:
                counts[code] += 1
        return counts

    counts = val_label_counts()
    for code in LABEL_CODES:
        deficit = min_per_label - counts[code]
        if deficit <= 0:
            continue
        candidates = [pid for pid in patients if assignment[pid] == "train" and code in patient_labels[pid]]
        # 优先搬影像数少的患者，对整体比例扰动最小
        candidates.sort(key=lambda pid: (len(patient_images[pid]), pid))
        for patient_id in candidates[:deficit]:
            assignment[patient_id] = "val"
            moved.append(patient_id)
            for label in patient_labels[patient_id]:
                counts[label] += 1

    return assignment, sorted(moved)


# ---------------------------------------------------------------- 清单落盘


def _sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def save_patient_splits(
    assignment: dict[int, str],
    entries: list[ImageEntry],
    val_ratio: float,
    seed: int,
    moved_patients: list[int] | None = None,
    path: Path | None = None,
) -> Path:
    """只落患者级划分，不落 11 万条影像级映射。

    影像 → 患者的对应关系本来就在 Data_Entry 里，再存一份 image → split
    只是把同样的事实写两遍（还要多出 4MB）。存患者列表，几百 KB，
    读的时候用 Data_Entry 反查即可，语义也更清楚：划分是患者级的。
    """
    path = path or PATIENT_SPLIT_FILE
    val_patients = sorted(p for p, s in assignment.items() if s == "val")
    train_patients = sorted(p for p, s in assignment.items() if s == "train")

    payload = {
        "meta": {
            "generated_by": "ml/scripts/prepare_data.py",
            "seed": seed,
            "val_ratio": val_ratio,
            "strategy": "patient-level random + rare-label backfill",
            "moved_for_rare_labels": list(moved_patients or []),
            "note": "test 集不在此文件内，由官方 test_list.txt 决定",
            "source_sha256": {
                p.name: _sha256_of(p)
                for p in (DATA_ENTRY_FILE, TRAIN_VAL_LIST, TEST_LIST)
                if p.exists()
            },
            "image_counts": {
                "train": sum(1 for e in entries if assignment.get(e.patient_id) == "train"),
                "val": sum(1 for e in entries if assignment.get(e.patient_id) == "val"),
            },
        },
        "val_patients": val_patients,
        "train_patients": train_patients,
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def load_patient_splits(path: Path | None = None) -> tuple[dict[int, str], dict]:
    path = path or PATIENT_SPLIT_FILE
    payload = json.loads(path.read_text(encoding="utf-8"))
    assignment: dict[int, str] = {}
    for patient_id in payload.get("val_patients", []):
        assignment[int(patient_id)] = "val"
    for patient_id in payload.get("train_patients", []):
        assignment[int(patient_id)] = "train"
    return assignment, payload.get("meta", {})


def resolve_image_splits(
    entries: list[ImageEntry],
    assignment: dict[int, str],
    test_images: list[str],
) -> dict[str, str]:
    """合成 image_index -> train/val/test。

    官方 test_list 优先于患者划分：测试集是官方冻结的，不能因为某个患者
    恰好不在 patient_splits 里就被划到训练侧。
    """
    test_set = set(test_images)
    splits: dict[str, str] = {}
    for entry in entries:
        if entry.image_index in test_set:
            splits[entry.image_index] = "test"
            continue
        split = assignment.get(entry.patient_id)
        if split is None:
            raise KeyError(
                f"{entry.image_index} 的患者 {entry.patient_id} 不在划分清单里，"
                "划分文件与标注表可能不是同一版本"
            )
        splits[entry.image_index] = split
    return splits


# ---------------------------------------------------------------- 统计


def label_distribution(
    entries: list[ImageEntry], splits: dict[str, str] | None = None
) -> dict[str, dict[str, int]]:
    """按类别 × 划分统计正例数。splits 为空时只统计全集。"""
    buckets = ("train", "val", "test") if splits else ("all",)
    stats = {code: {b: 0 for b in buckets} for code in LABEL_CODES}
    statistics = {b: 0 for b in buckets}  # 每个划分的影像总数
    normal = {b: 0 for b in buckets}

    for entry in entries:
        bucket = splits.get(entry.image_index, "all") if splits else "all"
        statistics[bucket] += 1
        if entry.is_normal:
            normal[bucket] += 1
        for code in entry.labels:
            stats[code][bucket] += 1

    stats["__total__"] = statistics
    stats["__normal__"] = normal
    return stats
