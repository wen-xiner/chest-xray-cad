"""图像预处理：把任意尺寸的胸片变成网络能吃的张量。

单独抽出来的原因：这是整条链路里最容易埋 bug 又最难发现的一段。
ChestX-ray14 是 8bit 灰度 PNG，而 DenseNet-121 的 ImageNet 预训练权重
期望 3 通道 224×224、且按 ImageNet 的均值方差归一化。通道数不对、归一化
漏掉、宽高比处理错，训练照样能跑起来（loss 会降），但指标永远上不去，
而且看不出是哪里错的。

这里只用 PIL + numpy，不依赖 torch，所以没有 GPU 的机器上也能验证一遍。
torch 那一侧（dataset.py）只是把这些函数包成 Dataset，不再重复实现。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image

# ImageNet 预训练权重的标准归一化参数。
# 胸片是灰度图，复制成 3 通道后沿用这套统计量是通行做法（CheXNet 亦如此）；
# 换成数据集自身统计量并不会带来稳定收益，反而让预处理与预训练权重不匹配。
IMAGENET_MEAN = (0.485, 0.456, 0.406)
IMAGENET_STD = (0.229, 0.224, 0.225)

DEFAULT_SIZE = 224


def load_gray(path: str | Path) -> Image.Image:
    """以灰度读入。ChestX-ray14 的 PNG 本身就是 8bit 单通道。"""
    with Image.open(path) as image:
        return image.convert("L")


def resize_keep_ratio(image: Image.Image, size: int) -> Image.Image:
    """等比缩放到短边 = size，再居中裁剪成 size×size。

    直接用 resize((size, size)) 会把胸片压变形：原始宽高比在 0.7~1.4 之间
    浮动，非等比拉伸会改变心脏轮廓与肋间隙的比例，而这正是判读依据。
    等比缩放 + 居中裁剪只在边缘丢一点，不改变解剖结构形态。
    """
    width, height = image.size
    scale = size / min(width, height)
    new_size = (max(size, round(width * scale)), max(size, round(height * scale)))
    resized = image.resize(new_size, Image.Resampling.BILINEAR)

    left = (resized.width - size) // 2
    top = (resized.height - size) // 2
    return resized.crop((left, top, left + size, top + size))


def to_model_input(image: Image.Image, size: int = DEFAULT_SIZE) -> np.ndarray:
    """灰度图 → (3, size, size) float32，已按 ImageNet 归一化。

    返回 NCHW 而不是 HWC，是为了对 torch 与 onnxruntime 都直接可用
    （两者都吃 NCHW），避免训练侧和部署侧各写一份转换逻辑。
    """
    gray = resize_keep_ratio(image.convert("L"), size)
    array = np.asarray(gray, dtype=np.float32) / 255.0
    array = np.repeat(array[None, :, :], 3, axis=0)  # (3, H, W)

    mean = np.asarray(IMAGENET_MEAN, dtype=np.float32).reshape(3, 1, 1)
    std = np.asarray(IMAGENET_STD, dtype=np.float32).reshape(3, 1, 1)
    return (array - mean) / std


def preprocess_file(path: str | Path, size: int = DEFAULT_SIZE) -> np.ndarray:
    return to_model_input(load_gray(path), size)


def random_hflip(array: np.ndarray) -> np.ndarray:
    """水平翻转。胸片可以做（左右肺标反转不影响病理），但不能做垂直翻转
    —— 上下翻转会把膈肌翻到肺尖，解剖语义完全错乱。"""
    return array[:, :, ::-1]


def random_brightness_contrast(
    array: np.ndarray, brightness: float = 0.15, contrast: float = 0.15, rng=None
) -> np.ndarray:
    """在归一化后的张量上做亮度/对比度扰动。

    注意必须在归一化之后、以「乘性/加性偏移」的方式做：回到 0-255 空间
    再归一化会引入两次量化，且与 IMAGENET_MEAN 的偏移不一致。
    """
    rng = rng or np.random.default_rng()
    if brightness > 0:
        array = array + rng.uniform(-brightness, brightness)
    if contrast > 0:
        factor = 1.0 + rng.uniform(-contrast, contrast)
        array = (array - array.mean()) * factor + array.mean()
    return array.astype(np.float32)
