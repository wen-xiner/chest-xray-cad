"""训练与验证用的数据集。

对应方案说明第五、七、八节：
- 主数据集 ChestX-ray14 提供 14 类多标签监督与边界框（分类 + 定位评测）；
- 分割子集 SIIM-ACR 提供像素级掩膜（分割分支与 Dice 评测）；
- 两个任务共享编码器，训练时按 sampling_ratio 交替采样批次。

三条设计原则，都是为了「换一台机器接手就能直接跑」：

1. **纯逻辑与 torch 分离**：索引构建、标签矩阵、采样权重、缓存转换都不碰
   torch，所以在没有 GPU、装不了 torch 的机器上也能把数据侧完整验证一遍。
   torch 缺失时模块仍可导入，只有实例化 Dataset 才会明确报错。

2. **缓存优先**：ChestX-ray14 原图是 1024×1024，每次训练直接读原图会让磁盘
   成为瓶颈（方案第七节第四步专门提到这点）。这里把缩放后的结果一次性写成
   小尺寸 PNG，训练时只读缓存。构建一次约 4GB，换来的是每个 epoch 少解压
   十几万张 1024 方图。

3. **路径全部来自配置，缺什么就明确说缺什么**：接手的人最怕的是跑到一半
   才发现少文件。--check 会在不读任何图片的前提下把索引、标签、路径全验一遍。

用法（仓库根目录）：
    python ml/scripts/dataset.py --check                 # 只验索引与标签，不读图片
    python ml/scripts/dataset.py --build-cache           # 生成分类缓存（要数据集已解压）
    python ml/scripts/dataset.py --build-cache --seg     # 生成分割缓存（含掩膜）

产物：
    ml/data/cache/image_index.json      影像文件名 → 实际路径（避免每次遍历目录）
    ml/data/cache/cls/                 224×224 灰度缓存
    ml/data/cache/seg/                 512×512 影像与掩膜缓存
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Sequence

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dataset_meta as dm  # noqa: E402
import preprocess as pp  # noqa: E402

try:  # 训练机上才有；本机装不了 torch，模块其余部分要能独立工作
    import torch
    from torch.utils.data import Dataset

    HAS_TORCH = True
except ImportError:  # pragma: no cover
    HAS_TORCH = False

CACHE_ROOT = dm.ML_ROOT / "data" / "cache"
IMAGE_INDEX_FILE = CACHE_ROOT / "image_index.json"


# ---------------------------------------------------------------- 索引


@dataclass(frozen=True)
class Sample:
    """一条训练样本。

    labels 为空表示这条样本只参与分割任务（SIIM-ACR 不提供 14 类标签），
    mask_path 为空表示只参与分类任务。两者都为空属于配置错误，构建时会拦掉。
    """

    image_id: str
    image_path: Path
    labels: tuple[int, ...] | None = None
    mask_path: Path | None = None
    patient_id: int | None = None


def scan_image_paths(root: Path, refresh: bool = False, cache_file: Path | None = None) -> dict[str, Path]:
    """遍历数据集目录，建立 文件名 → 路径 的映射。

    ChestX-ray14 解压后可能是平铺的，也可能是 images_001/images/ 这样的分层，
    取决于从哪个渠道下载。按文件名建映射对两种结构都成立（该数据集的文件名
    全局唯一），不必假设目录层级。

    结果缓存到 json：11 万次 os.scandir 在机械盘上要跑几十秒，每次训练都扫
    一遍没有必要；数据集没变时直接读缓存。
    """
    cache_file = cache_file or IMAGE_INDEX_FILE
    if not refresh and cache_file.exists():
        payload = json.loads(cache_file.read_text(encoding="utf-8"))
        if payload.get("root") == str(root):
            return {name: Path(path) for name, path in payload["images"].items()}

    if not root.exists():
        raise FileNotFoundError(f"数据集目录不存在：{root}")

    images: dict[str, Path] = {}
    for path in root.rglob("*.png"):
        images.setdefault(path.name, path)

    cache_file.parent.mkdir(parents=True, exist_ok=True)
    cache_file.write_text(
        json.dumps(
            {"root": str(root), "count": len(images), "images": {k: str(v) for k, v in images.items()}},
            ensure_ascii=False,
        ),
        encoding="utf-8",
    )
    return images


def build_classification_samples(
    entries: Sequence[dm.ImageEntry],
    split_map: dict[str, str],
    split: str,
    image_paths: dict[str, Path],
) -> tuple[list[Sample], list[str]]:
    """按划分取样本，返回 (样本列表, 找不到文件的影像名)。

    找不到的影像不静默跳过：丢几百张不会报错，但会让复现的样本数与论文对不上，
    而且往往说明解压不全或缓存目录混进了别的数据集。
    """
    samples: list[Sample] = []
    missing: list[str] = []

    for entry in entries:
        if split_map.get(entry.image_index) != split:
            continue
        path = image_paths.get(entry.image_index)
        if path is None:
            missing.append(entry.image_index)
            continue
        samples.append(
            Sample(
                image_id=entry.image_index,
                image_path=path,
                labels=entry.vector(),
                patient_id=entry.patient_id,
            )
        )
    return samples, missing


def build_label_matrix(samples: Sequence[Sample]) -> np.ndarray:
    """堆成 (样本数, 14) 的 0/1 矩阵，供算 pos_weight 与评估用。"""
    rows = [s.labels for s in samples if s.labels is not None]
    if not rows:
        return np.zeros((0, len(dm.LABEL_CODES)), dtype=np.float32)
    return np.asarray(rows, dtype=np.float32)


# ---------------------------------------------------------------- 采样


def compute_sample_weights(
    label_matrix: np.ndarray, power: float = 0.5, max_ratio: float = 8.0
) -> np.ndarray:
    """按「含有的稀有类」给样本加权，用于加权随机采样。

    为什么在损失函数之外还要做这一步：Hernia 只有 141 例，pos_weight 会算到
    600 左右，这么极端的权重乘在正例梯度上会让训练不稳定，甚至把分类头推向
    常数输出。方案第八节用的是逐类加权交叉熵，那仍然是对的做法；这里提供的
    过采样是可选的补充手段，对应方案第十一节「若指标未达标的降级尝试」。

    power 取平方根是为了压住权重差异；max_ratio 把单个样本相对中位数的倍数封顶，
    避免 Hernia 样本垄断整个 epoch。
    """
    if label_matrix.size == 0:
        return np.array([], dtype=np.float64)

    positive_ratio = label_matrix.mean(axis=0)
    class_weight = np.zeros_like(positive_ratio, dtype=np.float64)

    # 只对「确实出现过正例」的列算权重。全 0 列若也参与倒数，会算出上千的权重，
    # 把有效列的相对差异全部压平，采样退化成均匀采样。
    valid = positive_ratio > 1e-6
    if not valid.any():
        return np.ones(len(label_matrix)) / len(label_matrix)

    class_weight[valid] = (1.0 / positive_ratio[valid]) ** power
    class_weight[valid] /= class_weight[valid].mean()

    weights = (label_matrix * class_weight).max(axis=1)

    # 全 0 行（正常片）不含任何稀有类，按含病样本的中位数处理，
    # 否则它们的权重恒为 0，正常片会被彻底排除在采样之外。
    normal = label_matrix.sum(axis=1) == 0
    reference = np.median(weights[~normal]) if (~normal).any() else 1.0
    if normal.any():
        weights[normal] = reference
    if reference <= 0:
        return np.ones(len(label_matrix)) / len(label_matrix)

    # 先换成相对中位数的倍数再封顶，最后归一化成采样概率
    weights = weights / reference
    weights = np.clip(weights, 1.0 / max_ratio, max_ratio)
    return weights / weights.sum()


class AlternatingBatchSampler:
    """分类与分割按比例交替出批次的采样器。

    必须按「整批」交替而不是「整样本」混合：分类样本的 target 是 14 维向量，
    分割样本的 target 是 512×512 掩膜，两者 size 不同，混进同一个 batch 会在
    collate 阶段直接崩掉。方案第八节（二）说的「交替采样批次」就是这个意思。

    每个 batch 内部仍随机打乱，训练前对全体索引做一次固定种子的 permutation，
    保证不同 epoch 的样本顺序不同但可复现。
    """

    def __init__(
        self,
        cls_count: int,
        seg_count: int,
        batch_size: int,
        ratio: tuple[int, int] = (4, 1),
        seed: int = 0,
        drop_last: bool = True,
    ) -> None:
        if batch_size <= 0:
            raise ValueError("batch_size 必须为正")
        self.cls_count = cls_count
        self.seg_count = seg_count
        self.batch_size = batch_size
        self.ratio = ratio
        self.seed = seed
        self.drop_last = drop_last
        self.epoch = 0

    def __len__(self) -> int:
        # 批次数按分类侧配额算：一个周期 = ratio[1] 个分类批 + 1 个分割批
        if self.cls_count == 0:
            per_cycle = max(1, self.seg_count // self.batch_size)
            return per_cycle
        cls_batches = self.cls_count // self.batch_size
        cycles = max(1, self.ratio[1])
        return cls_batches + (cls_batches // cycles if self.seg_count else 0)

    def set_epoch(self, epoch: int) -> None:
        """DataLoader 每个 epoch 前调用，让 shuffle 随 epoch 变化。"""
        self.epoch = epoch

    def __iter__(self):
        rng = np.random.default_rng(self.seed + self.epoch)

        cls_indices = rng.permutation(self.cls_count)
        seg_indices = rng.permutation(self.seg_count) if self.seg_count else np.array([], dtype=int)
        # 分割样本的全局索引在分类样本之后，便于 DataLoader 用 ConcatDataset
        seg_indices = seg_indices + self.cls_count

        cls_batches = [
            cls_indices[i : i + self.batch_size]
            for i in range(0, max(0, len(cls_indices) - self.batch_size + 1), self.batch_size)
        ]
        seg_batches = [
            seg_indices[i : i + self.batch_size]
            for i in range(0, max(0, len(seg_indices) - self.batch_size + 1), self.batch_size)
        ]

        cls_per_cycle, seg_per_cycle = self.ratio
        batches: list[np.ndarray] = []
        cls_i = seg_i = 0
        while cls_i < len(cls_batches) or seg_i < len(seg_batches):
            for _ in range(cls_per_cycle):
                if cls_i < len(cls_batches):
                    batches.append(cls_batches[cls_i])
                    cls_i += 1
            for _ in range(seg_per_cycle):
                if seg_i < len(seg_batches):
                    batches.append(seg_batches[seg_i])
                    seg_i += 1
        for batch in batches:
            yield batch.tolist()


# ---------------------------------------------------------------- 缓存


def build_image_cache(
    image_paths: Iterable[Path],
    out_dir: Path,
    size: int,
    decoder=None,
    overwrite: bool = False,
) -> int:
    """把影像批量转成小尺寸灰度 PNG 缓存，返回新写入的数量。

    用 PNG 而不是 npy 堆叠：单张缓存独立落盘，中断后可以续跑，也不会因为
    一次写入失败把整个大文件写坏。256 灰度 PNG 在 CPU 上解压约 1ms，
    远快于读一张 1024 的原图再插值。
    """
    out_dir.mkdir(parents=True, exist_ok=True)
    written = 0
    for path in image_paths:
        target = out_dir / f"{path.stem}.png"
        if target.exists() and not overwrite:
            continue
        with Image.open(path) as image:
            resized = pp.resize_keep_ratio(image.convert("L"), size)
            resized.save(target, format="PNG", optimize=True)
        written += 1
        if written % 5000 == 0:
            print(f"  已缓存 {written} 张…", flush=True)
    return written


# ---------------------------------------------------------------- 分割子集（SIIM-ACR）


def decode_rle(rle: str, height: int = 1024, width: int = 1024) -> np.ndarray:
    """把 SIIM-ACR 的 RLE 编码解码成布尔掩膜。

    这个数据集的掩膜并不以图片形式提供：官方发布的是一张 csv，每行是
    「影像 ID + 一串游程编码」，无气胸的影像编码为 -1。编码规则是
    **列优先**展平、1-based、成对的 (起点, 长度)。

    不实现这一步，分割分支根本读不到真值；而这里最容易错的就是
    「行优先还是列优先」——错了之后掩膜整体转置，Dice 会低得莫名其妙
    但不会报任何错。
    """
    rle = (rle or "").strip()
    if not rle or rle == "-1":
        return np.zeros((height, width), dtype=bool)

    values = np.array(rle.split(), dtype=np.int64)
    if values.size % 2 != 0:
        raise ValueError(f"RLE 长度不是偶数，格式有问题：{rle[:40]}")

    flat = np.zeros(height * width, dtype=bool)
    starts = values[0::2] - 1  # 官方编码是 1-based
    lengths = values[1::2]
    for start, length in zip(starts, lengths):
        if start < 0 or start + length > flat.size:
            raise ValueError(f"RLE 越界：起点 {start + 1}、长度 {length}")
        flat[start : start + length] = True

    return flat.reshape((height, width), order="F")


def encode_rle(mask: np.ndarray) -> str:
    """decode_rle 的逆操作，主要给测试和伪造掩膜用。

    没有病灶时返回 "-1"，与官方格式保持一致。
    """
    flat = np.asarray(mask, dtype=bool).reshape(-1, order="F")
    if not flat.any():
        return "-1"

    padded = np.concatenate([[False], flat, [False]])
    changes = np.flatnonzero(padded[1:] != padded[:-1])
    starts = changes[0::2] + 1  # 转回 1-based
    lengths = changes[1::2] - changes[0::2]
    return " ".join(f"{s} {l}" for s, l in zip(starts, lengths))


def load_seg_rle(path: Path) -> dict[str, list[str]]:
    """读取 train-rle.csv，键是影像 ID，值是该影像的全部游程串。

    同一张影像可能有多个病灶、多行记录，需要合并后再解码，
    只取第一行会漏掉除第一个连通域之外的所有病灶。
    """
    import csv

    result: dict[str, list[str]] = {}
    with path.open(newline="", encoding="utf-8") as fh:
        reader = csv.reader(fh)
        header = next(reader, None)
        if header and "ImageId" not in header[0]:
            raise ValueError(f"不像官方的 train-rle.csv，表头是：{header}")
        for row in reader:
            if len(row) < 2:
                continue
            image_id, rle = row[0].strip(), row[1].strip()
            if image_id:
                result.setdefault(image_id, []).append(rle)
    return result


def merge_rle(rles: Sequence[str], height: int = 1024, width: int = 1024) -> np.ndarray:
    """把同一影像的多条游程合并成一个掩膜。"""
    merged = np.zeros((height, width), dtype=bool)
    for rle in rles:
        merged |= decode_rle(rle, height, width)
    return merged


def build_segmentation_samples(
    seg_root: Path,
    rle_csv: Path,
    limit: int = 0,
) -> tuple[list[Sample], list[str]]:
    """构建分割子集样本，返回 (样本列表, 缺失影像 ID)。

    影像目录结构按官方解压后的常见形态处理：
        seg_root/dicom-images-train/<uid>/<uid>.dcm

    注意：这一支本机无法验证（没有 SIIM-ACR 数据），首次在训练机上运行时
    请先跑 --check-seg 确认路径与掩膜都能对上，再开始训练。
    """
    rle_map = load_seg_rle(rle_csv)
    samples: list[Sample] = []
    missing: list[str] = []

    for image_id in sorted(rle_map):
        candidate = seg_root / image_id / f"{image_id}.dcm"
        if not candidate.exists():
            # 兼容平铺结构
            flat = seg_root / f"{image_id}.dcm"
            if flat.exists():
                candidate = flat
            else:
                missing.append(image_id)
                continue

        positives = [r for r in rle_map[image_id] if r != "-1"]
        samples.append(
            Sample(
                image_id=image_id,
                image_path=candidate,
                # mask_path 留空：掩膜不在磁盘上，由 RLE 现算（见 build_seg_cache /
                # SiimAcrDataset），这里不装作有个掩膜文件
                mask_path=None,
                labels=None,
            )
        )
        if limit and len(samples) >= limit:
            break

    return samples, missing


def build_seg_cache(
    seg_root: Path,
    rle_csv: Path,
    out_dir: Path,
    size: int = 512,
    limit: int = 0,
    overwrite: bool = False,
) -> tuple[int, int]:
    """把分割子集的 DICOM 与 RLE 掩膜一起转成小尺寸 PNG 缓存。

    返回 (新写入影像数, 新写入掩膜数)。掩膜必须与影像同尺寸落地，
    否则训练时每张都要现解 1024×1024 的游程，一个 epoch 会多花几分钟。
    """
    rle_map = load_seg_rle(rle_csv)
    image_dir = out_dir / "images"
    mask_dir = out_dir / "masks"
    image_dir.mkdir(parents=True, exist_ok=True)
    mask_dir.mkdir(parents=True, exist_ok=True)

    samples, _ = build_segmentation_samples(seg_root, rle_csv, limit=limit)
    n_images = n_masks = 0

    for sample in samples:
        image_target = image_dir / f"{sample.image_id}.png"
        mask_target = mask_dir / f"{sample.image_id}.png"

        if overwrite or not image_target.exists():
            gray = load_dicom_gray(sample.image_path)
            pp.resize_keep_ratio(gray, size).save(image_target, format="PNG", optimize=True)
            n_images += 1

        if overwrite or not mask_target.exists():
            mask = merge_rle(rle_map[sample.image_id])
            mask_image = Image.fromarray((mask.astype(np.uint8) * 255), mode="L")
            pp.resize_keep_ratio(mask_image, size).save(mask_target, format="PNG", optimize=True)
            n_masks += 1

        if (n_images + n_masks) % 2000 == 0 and (n_images or n_masks):
            print(f"  分割缓存：影像 {n_images} / 掩膜 {n_masks}…", flush=True)

    return n_images, n_masks


def load_dicom_gray(path: Path) -> Image.Image:
    """读 DICOM 并转成 8bit 灰度。分割子集是 DICOM，分类主数据集是 PNG。"""
    import pydicom

    dataset = pydicom.dcmread(str(path))
    pixels = dataset.pixel_array.astype(np.float32)

    # 按窗宽窗位映射到 0-255；缺失时用 1%/99% 分位拉伸，比 min/max 稳定
    slope = float(getattr(dataset, "RescaleSlope", 1) or 1)
    intercept = float(getattr(dataset, "RescaleIntercept", 0) or 0)
    pixels = pixels * slope + intercept

    low, high = np.percentile(pixels, [1, 99])
    if high - low < 1e-6:
        low, high = float(pixels.min()), float(pixels.max())
    if high - low < 1e-6:
        return Image.fromarray(np.zeros(pixels.shape, dtype=np.uint8))

    scaled = np.clip((pixels - low) / (high - low), 0.0, 1.0)
    if str(getattr(dataset, "PhotometricInterpretation", "")).upper() == "MONOCHROME1":
        scaled = 1.0 - scaled  # 反相显示，否则黑白颠倒
    return Image.fromarray((scaled * 255).astype(np.uint8))


# ---------------------------------------------------------------- torch 数据集


if HAS_TORCH:

    class ChestXray14Dataset(Dataset):
        """分类数据集：返回 (图像张量, 14 维标签)。

        augment=True 时只做方案允许的增强：水平翻转、小角度旋转、亮度对比度抖动。
        刻意不做垂直翻转——那会把膈肌翻到肺尖，解剖语义完全错乱。
        """

        def __init__(
            self,
            samples: Sequence[Sample],
            size: int = 224,
            cache_dir: Path | None = None,
            augment: bool = False,
            seed: int = 0,
        ) -> None:
            self.samples = list(samples)
            self.size = size
            self.cache_dir = cache_dir
            self.augment = augment
            self.seed = seed
            self._rng: np.random.Generator | None = None

        def __len__(self) -> int:
            return len(self.samples)

        def _worker_rng(self) -> np.random.Generator:
            # 每个 worker 用不同的种子，否则多进程增强的随机序列会完全一致
            if self._rng is None:
                info = torch.utils.data.get_worker_info()
                seed = self.seed if info is None else self.seed + info.id * 100003
                self._rng = np.random.default_rng(seed)
            return self._rng

        def _load(self, sample: Sample) -> np.ndarray:
            path = sample.image_path
            if self.cache_dir is not None:
                cached = self.cache_dir / f"{path.stem}.png"
                if cached.exists():
                    path = cached
            with Image.open(path) as image:
                return pp.to_model_input(image, self.size)

        def __getitem__(self, index: int):
            sample = self.samples[index]
            array = self._load(sample)

            if self.augment:
                rng = self._worker_rng()
                if rng.random() < 0.5:
                    array = np.ascontiguousarray(pp.random_hflip(array))
                array = pp.random_brightness_contrast(
                    array, brightness=0.15, contrast=0.15, rng=rng
                )

            image = torch.from_numpy(np.ascontiguousarray(array))
            labels = torch.tensor(sample.labels or (0,) * len(dm.LABEL_CODES), dtype=torch.float32)
            return image, labels

    class SiimAcrDataset(Dataset):
        """分割数据集：返回 (图像张量, 1×H×W 掩膜张量)。

        这个数据集的掩膜是 RLE 编码而不是图片，所以有三条获取路径，按速度排序：
        缓存 PNG → 现算 RLE → 磁盘掩膜文件。训练时应该先跑 --build-cache --seg
        把缓存建好，否则每张图现解 1024×1024 游程会拖慢一个量级。
        """

        def __init__(
            self,
            samples: Sequence[Sample],
            size: int = 512,
            cache_dir: Path | None = None,
            rle_map: dict[str, list[str]] | None = None,
            augment: bool = False,
            seed: int = 0,
        ) -> None:
            self.samples = list(samples)
            self.size = size
            self.cache_dir = cache_dir
            self.rle_map = rle_map
            self.augment = augment
            self.seed = seed
            self._rng: np.random.Generator | None = None

        def __len__(self) -> int:
            return len(self.samples)

        def _worker_rng(self) -> np.random.Generator:
            if self._rng is None:
                info = torch.utils.data.get_worker_info()
                seed = self.seed if info is None else self.seed + info.id * 100003
                self._rng = np.random.default_rng(seed)
            return self._rng

        def _load_image(self, sample: Sample) -> Image.Image:
            if self.cache_dir is not None:
                cached = self.cache_dir / "images" / f"{sample.image_id}.png"
                if cached.exists():
                    with Image.open(cached) as image:
                        return image.convert("L")
            if sample.image_path.suffix.lower() in {".dcm", ".dicom"}:
                return load_dicom_gray(sample.image_path)
            with Image.open(sample.image_path) as image:
                return image.convert("L")

        def _load_mask(self, sample: Sample) -> np.ndarray:
            if self.cache_dir is not None:
                cached = self.cache_dir / "masks" / f"{sample.image_id}.png"
                if cached.exists():
                    with Image.open(cached) as mask:
                        array = np.asarray(pp.resize_keep_ratio(mask.convert("L"), self.size))
                    return array > 127

            if self.rle_map is not None and sample.image_id in self.rle_map:
                # 现算是 1024×1024，要缩到与影像一致后再二值化
                raw = merge_rle(self.rle_map[sample.image_id])
                mask_image = Image.fromarray((raw.astype(np.uint8) * 255), mode="L")
                array = np.asarray(pp.resize_keep_ratio(mask_image, self.size))
                return array > 127

            if sample.mask_path is not None and sample.mask_path.exists():
                with Image.open(sample.mask_path) as mask:
                    array = np.asarray(pp.resize_keep_ratio(mask.convert("L"), self.size))
                return array > 127

            raise FileNotFoundError(
                f"{sample.image_id} 既没有缓存掩膜、也没有 RLE 记录、也没有掩膜文件，"
                "分割任务无法进行"
            )

        def __getitem__(self, index: int):
            sample = self.samples[index]
            image = pp.to_model_input(self._load_image(sample), self.size)
            mask = self._load_mask(sample).astype(np.float32)[None, :, :]

            if self.augment and self._worker_rng().random() < 0.5:
                # 影像与掩膜必须同步翻转，否则监督信号与图像错位，
                # 模型会学到「掩膜在图像的另一侧」这种彻底的错误
                image = np.ascontiguousarray(pp.random_hflip(image))
                mask = np.ascontiguousarray(mask[:, :, ::-1])

            return (
                torch.from_numpy(np.ascontiguousarray(image)),
                torch.from_numpy(np.ascontiguousarray(mask)),
            )

else:  # pragma: no cover - 本机走这里

    class _MissingTorch:
        def __init__(self, *args, **kwargs):
            raise RuntimeError(
                "未安装 torch，无法构建 Dataset。数据侧逻辑可用 --check 验证，"
                "训练请在有 GPU 的机器上执行 pip install -r ml/requirements.txt"
            )

    ChestXray14Dataset = _MissingTorch  # type: ignore[assignment]
    SiimAcrDataset = _MissingTorch  # type: ignore[assignment]


# ---------------------------------------------------------------- 命令行自检


def _load_config(config_path: Path) -> dict:
    import yaml

    return yaml.safe_load(config_path.read_text(encoding="utf-8"))


def _report(title: str, samples: Sequence[Sample], missing: Sequence[str]) -> None:
    print(f"\n{title}")
    print(f"  样本数        {len(samples)}")
    print(f"  缺失文件      {len(missing)}")
    if missing:
        print(f"  前 5 个缺失   {missing[:5]}")
    matrix = build_label_matrix(samples)
    if matrix.size:
        positives = matrix.sum(axis=0).astype(int)
        empty = [code for code, count in zip(dm.LABEL_CODES, positives) if count == 0]
        print(f"  正例总数      {int(positives.sum())}")
        if empty:
            print(f"  ⚠️ 无正例类别 {empty}")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="数据集索引自检与缓存构建")
    parser.add_argument("--config", type=Path, default=dm.ML_ROOT / "configs" / "default.yaml")
    parser.add_argument("--check", action="store_true", help="只验索引与标签，不读图片")
    parser.add_argument("--build-cache", action="store_true", help="生成小尺寸缓存")
    parser.add_argument("--seg", action="store_true", help="同时处理分割子集")
    parser.add_argument("--refresh-index", action="store_true", help="重建目录索引")
    parser.add_argument("--overwrite", action="store_true", help="覆盖已有缓存")
    parser.add_argument("--limit", type=int, default=0, help="只处理前 N 张，用于试跑")
    args = parser.parse_args(argv)

    config = _load_config(args.config)
    images_root = (dm.ML_ROOT / config["data"]["chestxray14_root"]).resolve()

    if not dm.PATIENT_SPLIT_FILE.exists():
        print("✗ 还没有划分清单，先跑 ml/scripts/prepare_data.py")
        return 1

    entries = dm.load_entries()
    assignment, meta = dm.load_patient_splits()
    test_images = dm.load_image_list(dm.TEST_LIST)
    split_map = dm.resolve_image_splits(entries, assignment, test_images)
    print(f"划分清单 seed={meta.get('seed')} val_ratio={meta.get('val_ratio')}")

    if not images_root.exists():
        print(f"✗ 影像目录不存在：{images_root}")
        print("  另一台机器接手时先解压 ChestX-ray14，再把 config 里的路径指过去")
        return 1

    image_paths = scan_image_paths(images_root, refresh=args.refresh_index)
    print(f"已索引 {len(image_paths)} 张影像")

    total_missing = 0
    built: list[tuple[list[Sample], str]] = []
    for split in ("train", "val", "test"):
        samples, missing = build_classification_samples(entries, split_map, split, image_paths)
        # SIIM-ACR 的掩膜和分类数据集无关，这里只挑出有边界框的影像做定位评测子集标记，
        # 真正的分割样本由 build_segmentation_samples 单独构建
        _report(f"[分类] {split}", samples, missing)
        total_missing += len(missing)
        built.append((samples, split))

    if args.build_cache:
        cls_size = int(config["data"]["cls_size"])
        cache_dir = CACHE_ROOT / "cls"
        for samples, split in built:
            todo = [s.image_path for s in samples]
            if args.limit:
                todo = todo[: args.limit]
            print(f"\n构建 {split} 缓存 → {cache_dir}（{cls_size}×{cls_size}）")
            written = build_image_cache(todo, cache_dir, cls_size, overwrite=args.overwrite)
            print(f"  新写入 {written} 张")

    if args.seg:
        seg_root = (dm.ML_ROOT / config["data"]["siim_root"]).resolve()
        rle_csv = (dm.ML_ROOT / config["data"]["siim_rle"]).resolve()
        if not rle_csv.exists():
            print(f"\n✗ 找不到 SIIM-ACR 的 RLE 清单：{rle_csv}")
            return 1

        rle_map = load_seg_rle(rle_csv)
        positives = sum(1 for v in rle_map.values() if any(r != "-1" for r in v))
        print(f"\n[分割] RLE 清单 {len(rle_map)} 张影像，其中阳性 {positives} 张")
        print("  官方公布的数字是 12,047 张 / 阳性 2,669 张，对不上说明清单不全")

        if args.build_cache:
            seg_size = int(config["data"]["seg_size"])
            seg_cache = CACHE_ROOT / "seg"
            print(f"构建分割缓存 → {seg_cache}（{seg_size}×{seg_size}）")
            n_images, n_masks = build_seg_cache(
                seg_root, rle_csv, seg_cache, seg_size,
                limit=args.limit, overwrite=args.overwrite,
            )
            print(f"  新写入影像 {n_images} 张 / 掩膜 {n_masks} 张")

    if total_missing:
        print(f"\n⚠️ 共 {total_missing} 张影像文件缺失，训练前必须补齐，否则样本数与论文不符")
        return 1

    print("\n✓ 索引与标签自检通过")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
