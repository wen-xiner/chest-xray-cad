"""推理引擎。

引擎抽象让业务层与具体框架解耦：现在挂的是 MockEngine（假模型），
等真实模型训好导出 ONNX 后换成 OnnxEngine，调用方与数据库结构都不用改。

MockEngine 的输出不是随机噪声，而是与输入相关且可复现的：
- 分类概率由图像统计特征（均值、梯度能量）叠加固定种子噪声得到
- 热力图是若干高斯斑块与图像梯度相乘，使高响应区落在结构边缘附近
- 同一张影像永远得到同一组结果，便于对比与回归测试

⚠️ MockEngine 仅供链路联调，输出没有任何医学意义，不得用于任何真实判断。
"""

from __future__ import annotations

import hashlib
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import numpy as np
from PIL import Image

from app.core.labels import BBOX_LABEL_CODES, LABEL_BY_CODE, LABEL_CODES
from app.services import imaging


@dataclass
class LesionPrediction:
    code: str
    confidence: float
    bbox: tuple[float, float, float, float] | None = None  # 归一化 x, y, w, h
    area_ratio: float = 0.0


@dataclass
class PredictionResult:
    probabilities: dict[str, float] = field(default_factory=dict)
    lesions: list[LesionPrediction] = field(default_factory=list)
    heatmap: np.ndarray | None = None  # (H, W) float32, 0-1
    mask: np.ndarray | None = None  # (H, W) bool
    inference_ms: int = 0
    engine: str = "unknown"

    @property
    def has_finding(self) -> bool:
        return bool(self.lesions)

    def summary(self, limit: int = 3) -> str:
        if not self.lesions:
            return "未见明确异常"
        top = sorted(self.lesions, key=lambda x: x.confidence, reverse=True)[:limit]
        parts = [
            f"{LABEL_BY_CODE[item.code].name_zh if item.code in LABEL_BY_CODE else item.code}"
            f"（{item.confidence:.2f}）"
            for item in top
        ]
        return "提示：" + "、".join(parts)


class InferenceEngine(Protocol):
    name: str
    version: str
    input_size: int

    def predict(self, image_path: str | Path, threshold: float = 0.5) -> PredictionResult:
        ...


# ---------------------------------------------------------------- 工具


def _softmax(values: np.ndarray) -> np.ndarray:
    shifted = values - values.max()
    exp = np.exp(shifted)
    return exp / exp.sum()


def _seed_from_pixels(array: np.ndarray) -> int:
    """用像素内容派生种子。

    不能用整个文件的 sha256：DICOM 里 StudyInstanceUID、采集时间等元数据每次
    导出都可能不同，同一幅影像在不同文件里会算出不同种子，结果就不可复现。
    模型本身只看像素，种子也应当只由像素决定。
    """
    return int.from_bytes(hashlib.sha256(np.ascontiguousarray(array).tobytes()).digest()[:8], "big")


def _bbox_from_mask(mask: np.ndarray) -> tuple[tuple[float, float, float, float] | None, float]:
    if not mask.any():
        return None, 0.0
    rows = np.any(mask, axis=1)
    cols = np.any(mask, axis=0)
    y_idx = np.where(rows)[0]
    x_idx = np.where(cols)[0]
    h, w = mask.shape
    y0, y1 = int(y_idx[0]), int(y_idx[-1]) + 1
    x0, x1 = int(x_idx[0]), int(x_idx[-1]) + 1
    bbox = (x0 / w, y0 / h, (x1 - x0) / w, (y1 - y0) / h)
    return bbox, float(mask.mean())


def _jet_colormap(values: np.ndarray) -> np.ndarray:
    """近似的 jet 配色，把 0-1 映射为蓝→青→绿→黄→红。"""
    v = np.clip(values, 0.0, 1.0)
    red = np.clip(1.5 - np.abs(4.0 * v - 3.0), 0.0, 1.0)
    green = np.clip(1.5 - np.abs(4.0 * v - 2.0), 0.0, 1.0)
    blue = np.clip(1.5 - np.abs(4.0 * v - 1.0), 0.0, 1.0)
    rgb = np.stack([red, green, blue], axis=-1)
    return (rgb * 255.0).astype(np.uint8)


def save_heatmap(values: np.ndarray, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray(_jet_colormap(values)).save(path, format="PNG", optimize=True)
    return path


def save_mask(mask: np.ndarray, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.fromarray((mask.astype(np.uint8) * 255), mode="L").save(path, format="PNG", optimize=True)
    return path


# ---------------------------------------------------------------- 假模型


class MockEngine:
    """占位引擎：跑通链路用，输出无医学意义。"""

    name = "mock-multitask"
    version = "0.0.1-mock"
    input_size = 224

    def __init__(self, input_size: int = 224) -> None:
        self.input_size = input_size

    def _cam(self, array: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        """生成类激活图：高斯斑块 × 图像梯度，高响应区靠近结构边缘。"""
        size = array.shape[0]
        yy, xx = np.mgrid[0:size, 0:size].astype(np.float32)

        cam = np.zeros((size, size), dtype=np.float32)
        for _ in range(rng.integers(2, 4)):
            cy = rng.uniform(0.28, 0.72) * size
            cx = rng.uniform(0.28, 0.72) * size
            sigma = rng.uniform(0.08, 0.16) * size
            weight = rng.uniform(0.5, 1.0)
            cam += weight * np.exp(-((yy - cy) ** 2 + (xx - cx) ** 2) / (2 * sigma * sigma))

        grad_y, grad_x = np.gradient(array)
        grad = np.abs(grad_y) + np.abs(grad_x)
        peak = grad.max()
        if peak > 1e-6:
            grad = grad / peak
        cam = cam * (0.6 + 0.4 * grad)

        peak = cam.max()
        if peak > 1e-6:
            cam = cam / peak
        return cam.astype(np.float32)

    def _probabilities(self, array: np.ndarray, rng: np.random.Generator) -> np.ndarray:
        """图像越暗、纹理越强，整体报警倾向越高（模拟质量与异常的相关性）。"""
        mean = float(array.mean())
        grad = float(
            np.abs(np.gradient(array)[0]).mean() + np.abs(np.gradient(array)[1]).mean()
        )
        bias = (0.5 - mean) * 2.2 + grad * 1.5
        noise = rng.normal(0.0, 1.0, len(LABEL_CODES))
        logits = noise * 2.4 + bias
        return _softmax(logits)

    @staticmethod
    def _label_rng(seed: int, code: str) -> np.random.Generator:
        """按类别派生独立随机流。

        注意不能用内置 hash()：Python 对字符串的 hash 在每个进程启动时随机化，
        会导致同一张影像在不同进程里得到不同结果，破坏可复现性。
        """
        index = LABEL_CODES.index(code) if code in LABEL_CODES else 0
        return np.random.default_rng((seed ^ (index * 0x9E3779B1)) & 0xFFFFFFFF)

    def predict(self, image_path: str | Path, threshold: float = 0.5) -> PredictionResult:
        started = time.perf_counter()

        with imaging.load_display_image(image_path) as image:
            small = image.convert("L").resize(
                (self.input_size, self.input_size), Image.Resampling.BILINEAR
            )
        array = np.asarray(small, dtype=np.float32) / 255.0

        seed = _seed_from_pixels(array)
        rng = np.random.default_rng(seed)
        probs = self._probabilities(array, rng)

        probabilities = {code: float(p) for code, p in zip(LABEL_CODES, probs)}

        # 主热力图取置信度最高且支持定位的类别，保证与 lesions 自洽
        lesions: list[LesionPrediction] = []
        primary_cam: np.ndarray | None = None

        ranked = sorted(probabilities.items(), key=lambda kv: kv[1], reverse=True)
        for code, confidence in ranked:
            if code not in BBOX_LABEL_CODES:
                continue
            if confidence < threshold:
                continue
            cam = self._cam(array, self._label_rng(seed, code))
            bbox, area = _bbox_from_mask(cam >= 0.5)
            lesions.append(
                LesionPrediction(code=code, confidence=confidence, bbox=bbox, area_ratio=area)
            )
            if primary_cam is None:
                primary_cam = cam

        # 没有任何类别过阈值时，仍给出置信度最高类别的热力图，
        # 便于医师查看模型"看了哪里"，但 lesions 保持为空
        if primary_cam is None:
            top_code = ranked[0][0]
            fallback = top_code if top_code in BBOX_LABEL_CODES else BBOX_LABEL_CODES[0]
            primary_cam = self._cam(array, self._label_rng(seed, fallback))

        mask = primary_cam >= 0.5
        elapsed = int((time.perf_counter() - started) * 1000)

        return PredictionResult(
            probabilities=probabilities,
            lesions=lesions,
            heatmap=primary_cam,
            mask=mask,
            inference_ms=max(elapsed, 1),
            engine=f"{self.name}@{self.version}",
        )


class OnnxEngine:
    """ONNX Runtime 引擎骨架，权重就位后启用。

    目前未接入真实模型：__init__ 里惰性导入 onnxruntime，
    缺少依赖或权重文件时抛出明确错误，而不是静默降级成假模型。
    """

    name = "onnx-multitask"
    version = "unset"
    input_size = 224

    def __init__(self, model_path: str | Path, input_size: int = 224) -> None:
        try:
            import onnxruntime  # noqa: F401
        except ImportError as exc:  # pragma: no cover - 依赖未安装时才会走到
            raise RuntimeError(
                "未安装 onnxruntime，无法使用真实模型；请先安装后再切换引擎"
            ) from exc

        model_path = Path(model_path)
        if not model_path.exists():
            raise FileNotFoundError(f"模型权重不存在：{model_path}")

        self.model_path = model_path
        self.input_size = input_size
        self.version = model_path.stem

    def predict(self, image_path: str | Path, threshold: float = 0.5) -> PredictionResult:
        raise NotImplementedError(
            "真实 ONNX 推理尚未接入：需在模型导出后补前处理、推理与 CAM 生成"
        )


def get_engine(model_file: str | None = None, input_size: int = 224) -> InferenceEngine:
    """按配置选择引擎。model_file 为空时回退假模型，用于链路联调。"""
    if model_file:
        return OnnxEngine(model_file, input_size)
    return MockEngine(input_size)
