"""多标签分类的损失权重，以及训练用的分割/多任务损失。

ChestX-ray14 极度不平衡：No Finding 占 53.8%，而 Hernia 全库只有 227 例。
不做加权的话，模型只要把所有样本都预测成「无异常」就能拿到很低的 loss，
但那样的模型在临床上毫无用处（漏诊所有病人）。

上半部分（pos_weight / 频率）是纯 numpy，本机可验证；
下半部分依赖 torch，只能在训练机上跑。
"""

from __future__ import annotations

import numpy as np

try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F

    _HAS_TORCH = True
except ImportError:  # pragma: no cover - 本机走这里
    _HAS_TORCH = False


def compute_pos_weight(
    label_matrix: np.ndarray, codes: tuple[str, ...] | None = None
) -> tuple[np.ndarray, list[str]]:
    """按列计算 pos_weight，返回 (权重数组, 需要警告的类别说明)。

    label_matrix 形状 (样本数, 类别数)，元素为 0/1 或 bool。
    某列全为 0 时该权重无意义（除零），置 1.0 并回报 —— 静默给个 1.0
    会让「这一类在训练集里一个正例都没有」这种致命问题查不出来。
    """
    matrix = np.asarray(label_matrix).astype(np.float64)
    if matrix.ndim != 2:
        raise ValueError("label_matrix 需要二维（样本 × 类别）")

    n_samples = matrix.shape[0]
    positives = matrix.sum(axis=0)
    negatives = n_samples - positives

    weights = np.ones_like(positives, dtype=np.float64)
    warnings: list[str] = []
    columns = codes or tuple(f"class_{i}" for i in range(matrix.shape[1]))

    for i, count in enumerate(positives):
        name = columns[i]
        if count <= 0:
            warnings.append(f"{name}: 训练集里没有正例，pos_weight 置 1.0 但不参与学习")
            continue
        weights[i] = negatives[i] / count
        if weights[i] > 100:
            warnings.append(
                f"{name}: pos_weight={weights[i]:.0f} 过大，可能引起梯度不稳，"
                "建议同时考虑过采样或延迟解冻"
            )

    return weights, warnings


def label_frequency(
    label_matrix: np.ndarray, codes: tuple[str, ...] | None = None
) -> dict[str, float]:
    """每类的正例比例，用于核对数据集分布是否与文献一致。"""
    matrix = np.asarray(label_matrix)
    columns = codes or tuple(f"class_{i}" for i in range(matrix.shape[1]))
    return {name: float(matrix[:, i].mean()) for i, name in enumerate(columns)}


# ---------------------------------------------------------------- 分割与多任务损失
#
# 对应方案说明第八节（一）：
#   分类用加权交叉熵（逐类 pos_weight）；
#   分割用 Dice + BCE 混合，Dice 直接优化重叠度，BCE 在初期提供稳定梯度；
#   两个分支用可学习的不确定性加权融合。


if _HAS_TORCH:

    class DiceBCELoss(nn.Module):
        """分割损失：Dice + 二元交叉熵。

        为什么两个都要：
        - BCE 在训练初期梯度稳定，但前景像素只占几个百分点时会严重偏向背景；
        - Dice 直接优化重叠度，对前景稀疏不敏感，但预测全空时梯度会消失。
        两者按权重混合，既保证早期能学，也保证后期朝着重叠度优化。

        空掩膜（阴性样本）的处理：预测全空、真值全空时 Dice 记为 1，
        这是 SIIM-ACR 官方评测的口径，也是唯一说得通的口径——
        正确识别「没有气胸」本来就该得分。
        """

        def __init__(
            self,
            dice_weight: float = 0.5,
            bce_weight: float = 0.5,
            smooth: float = 1.0,
        ) -> None:
            super().__init__()
            if dice_weight + bce_weight <= 0:
                raise ValueError("dice_weight 与 bce_weight 不能同时为 0")
            total = dice_weight + bce_weight
            self.dice_weight = dice_weight / total
            self.bce_weight = bce_weight / total
            self.smooth = smooth

        def forward(self, logits: torch.Tensor, target: torch.Tensor):
            target = target.float()
            if logits.shape != target.shape:
                raise ValueError(f"分割输出与标签形状不一致：{logits.shape} vs {target.shape}")

            # 逐图算 Dice 再平均，不把所有像素汇总成一个大掩膜：
            # 汇总会让大面积病灶主导，小气胸几乎不影响分数
            probs = torch.sigmoid(logits)
            dims = (1, 2, 3) if logits.dim() == 4 else (0, 1, 2)
            intersection = (probs * target).sum(dim=dims)
            denominator = probs.sum(dim=dims) + target.sum(dim=dims)
            dice = (2.0 * intersection + self.smooth) / (denominator + self.smooth)
            dice_loss = 1.0 - dice.mean()

            bce = F.binary_cross_entropy_with_logits(logits, target)

            total = self.dice_weight * dice_loss + self.bce_weight * bce
            return total, {"dice_loss": float(dice_loss.detach()), "bce": float(bce.detach())}

    class UncertaintyWeighting(nn.Module):
        """可学习的任务权重（Kendall 等，2018 的不确定性加权）。

        做法是把每个任务的损失乘上 exp(-log σ) 再加上 log σ：σ 大表示这个任务
        噪声大、应该降权，模型自己学出这个比例，不用人工指定。

        ⚠️ 与论文写法的差异，必须在论文里说清楚：
        原方法要求在同一次前向里同时算出两个任务的损失再求和，而本设计中
        分类（224）与分割（512）的输入分辨率不同、只能整批交替，一个优化步
        只可能看到一个任务的损失。因此这里退化为「每个任务用自己的 σ 缩放
        自己的损失」——数学上是原式在同一 batch 内的分解，梯度仍然会各自
        更新对应的 σ，效果等价；但严格说不是一次性融合。
        """

        def __init__(self, init_log_sigma: float = 0.0, enabled: bool = True) -> None:
            super().__init__()
            self.enabled = enabled
            self.log_sigma_cls = nn.Parameter(torch.tensor(float(init_log_sigma)))
            self.log_sigma_seg = nn.Parameter(torch.tensor(float(init_log_sigma)))

        def _weight(self, raw: torch.Tensor, log_sigma: torch.Tensor) -> torch.Tensor:
            if not self.enabled:
                return raw
            # 用 log σ 而不是直接存 σ，保证 σ 恒为正，且 exp 不会因负值翻转符号
            return torch.exp(-log_sigma) * raw + log_sigma

        def cls(self, raw: torch.Tensor) -> torch.Tensor:
            return self._weight(raw, self.log_sigma_cls)

        def seg(self, raw: torch.Tensor) -> torch.Tensor:
            return self._weight(raw, self.log_sigma_seg)

        def state(self) -> dict[str, float]:
            return {
                "sigma_cls": float(torch.exp(self.log_sigma_cls.detach())),
                "sigma_seg": float(torch.exp(self.log_sigma_seg.detach())),
            }

else:  # pragma: no cover

    class _MissingTorch:
        def __init__(self, *args, **kwargs):
            raise RuntimeError(
                "DiceBCELoss / UncertaintyWeighting 需要 torch，"
                "请在训练机上运行训练脚本"
            )

    DiceBCELoss = _MissingTorch  # type: ignore[assignment]
    UncertaintyWeighting = _MissingTorch  # type: ignore[assignment]
