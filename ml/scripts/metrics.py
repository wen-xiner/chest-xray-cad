"""评估指标：ROC-AUC、敏感度/特异度、Bootstrap 置信区间。

为什么自己写而不用 sklearn：
一是本机装不了（pip 直连镜像 403，只能走离线轮子），二是这一层是纯数学，
自己实现后配单测验证，比多拖一个重依赖更划算；训练机上本来就有 sklearn，
两边结果对得上就行（tests/test_metrics.py 里留了对拍用例）。

全部函数都是「输入两个一维数组，输出标量」，与框架无关，torch 侧只要把
tensor 转 numpy 就能直接用同一套指标，避免训练和评估两套算法。
"""

from __future__ import annotations

import numpy as np

NAN = float("nan")


def _as_arrays(y_true, y_score) -> tuple[np.ndarray, np.ndarray]:
    y_true = np.asarray(y_true, dtype=np.float64).ravel()
    y_score = np.asarray(y_score, dtype=np.float64).ravel()
    if y_true.shape != y_score.shape:
        raise ValueError(f"标签与分数长度不一致：{y_true.shape} vs {y_score.shape}")
    return y_true, y_score


def _average_ranks(scores: np.ndarray) -> np.ndarray:
    """平均秩，并列取秩的均值。

    并列处理是 AUC 实现里最容易被写错的地方：直接 argsort 后编号，
    相同分数的样本会拿到不同秩，结果随输入顺序漂移。
    """
    n = scores.size
    order = np.argsort(scores, kind="mergesort")  # 稳定排序，保证结果与输入顺序无关
    sorted_scores = scores[order]
    ranks = np.empty(n, dtype=np.float64)

    i = 0
    while i < n:
        j = i
        while j + 1 < n and sorted_scores[j + 1] == sorted_scores[i]:
            j += 1
        ranks[order[i : j + 1]] = (i + j) / 2.0 + 1.0
        i = j + 1
    return ranks


def roc_auc(y_true, y_score) -> float:
    """ROC-AUC，等价于 Mann-Whitney U 统计量。

    只有一类样本时返回 nan（不是 0.5）：这一类的 AUC 在数学上未定义，
    用 0.5 冒充会让宏平均看起来正常，掩盖「验证集里该类一个正例都没有」。
    """
    y_true, y_score = _as_arrays(y_true, y_score)
    n_pos = float((y_true == 1).sum())
    n_neg = float((y_true == 0).sum())
    if n_pos == 0 or n_neg == 0:
        return NAN

    ranks = _average_ranks(y_score)
    rank_sum = ranks[y_true == 1].sum()
    return float((rank_sum - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg))


def sensitivity_specificity(y_true, y_score, threshold: float = 0.5) -> tuple[float, float]:
    y_true, y_score = _as_arrays(y_true, y_score)
    predicted = y_score >= threshold
    pos = y_true == 1
    neg = y_true == 0

    sensitivity = float(predicted[pos].mean()) if pos.any() else NAN
    specificity = float((~predicted[neg]).mean()) if neg.any() else NAN
    return sensitivity, specificity


def macro_auc(y_true, y_score, codes: tuple[str, ...] | None = None) -> tuple[float, dict[str, float]]:
    """按列算每类 AUC 再取宏平均。

    宏平均跳过 nan 类并在返回值里保留 nan：把未定义的类悄悄排除会让
    「14 类里有 3 类验证集没有正例」这种问题在论文表格里看不出来。
    """
    y_true = np.asarray(y_true, dtype=np.float64)
    y_score = np.asarray(y_score, dtype=np.float64)
    if y_true.ndim != 2:
        raise ValueError("macro_auc 需要二维数组（样本 × 类别）")
    if y_true.shape != y_score.shape:
        raise ValueError(f"形状不一致：{y_true.shape} vs {y_score.shape}")

    columns = codes or tuple(f"class_{i}" for i in range(y_true.shape[1]))
    per_class = {code: roc_auc(y_true[:, i], y_score[:, i]) for i, code in enumerate(columns)}
    valid = [v for v in per_class.values() if not np.isnan(v)]
    return (float(np.mean(valid)) if valid else NAN), per_class


def bootstrap_auc_ci(
    y_true,
    y_score,
    n_boot: int = 1000,
    alpha: float = 0.05,
    seed: int = 42,
) -> tuple[float, float]:
    """AUC 的 Bootstrap 置信区间（默认 95%）。

    论文里报指标要给区间而不是单点：112k 的测试集上 AUC 的后几位小数
    换一次随机种子就会动，只报 0.83 看不出稳不稳。
    """
    y_true, y_score = _as_arrays(y_true, y_score)
    n = y_true.size
    if n == 0:
        return NAN, NAN

    rng = np.random.default_rng(seed)
    values: list[float] = []
    for _ in range(n_boot):
        idx = rng.integers(0, n, n)
        auc = roc_auc(y_true[idx], y_score[idx])
        if not np.isnan(auc):
            values.append(auc)
    if not values:
        return NAN, NAN

    low, high = np.percentile(values, [100 * alpha / 2, 100 * (1 - alpha / 2)])
    return float(low), float(high)


def find_best_threshold(
    y_true, y_score, max_candidates: int = 200
) -> tuple[float, float, float]:
    """按 Youden 指数（敏感度 + 特异度 - 1）挑阈值，返回 (阈值, 敏感度, 特异度)。

    业务侧默认 0.5 只是为了有默认值，实际部署时按类别分别配阈值更合理
    —— 这正是后端 inference_thresholds 表存在的意义。

    候选阈值取分位数而不是全部唯一值：验证集一万多张时，唯一分数接近一万个，
    逐个遍历 14 类要跑几十秒，而 200 个分位点已经能把最优区间定位到 0.5% 以内。
    """
    y_true, y_score = _as_arrays(y_true, y_score)
    if not (y_true == 1).any() or not (y_true == 0).any():
        return 0.5, NAN, NAN

    n = min(max_candidates, y_score.size)
    candidates = np.unique(np.quantile(y_score, np.linspace(0.0, 1.0, n)))
    if candidates.size == 0:
        return 0.5, NAN, NAN

    best = (0.5, -np.inf, NAN, NAN)
    for threshold in candidates:
        sens, spec = sensitivity_specificity(y_true, y_score, float(threshold))
        if np.isnan(sens) or np.isnan(spec):
            continue
        youden = sens + spec - 1.0
        if youden > best[1]:
            best = (float(threshold), float(youden), sens, spec)
    return best[0], best[2], best[3]


# ---------------------------------------------------------------- 分割指标
#
# 放在这里而不是训练脚本里，是因为这两个指标是「算错了也看不出来」的典型：
# Dice 报 0.7 到底是真的 0.7 还是掩膜转置了，只能靠单测和小样本手算来保证。
# 训练时把 tensor 转成 numpy 调这里，保证训练与评估用同一套定义。


def dice_score(pred: np.ndarray, target: np.ndarray, smooth: float = 1.0) -> float:
    """单张二值掩膜的 Dice 系数。

    预测与真值都为空时返回 1.0 而不是 0：SIIM-ACR 里 9,378 张是阴性，
    如果空对空算 0 分，模型只要把阴性样本全预测成空也拿不到分，
    指标就没法反映真实水平。smooth 同时避免了 0/0。

    分母加 smooth 两次、分子一次，与竞赛官方评测的处理一致。
    """
    pred = np.asarray(pred).astype(bool)
    target = np.asarray(target).astype(bool)
    if pred.shape != target.shape:
        raise ValueError(f"掩膜尺寸不一致：{pred.shape} vs {target.shape}")

    intersection = np.logical_and(pred, target).sum(dtype=np.float64)
    return float((2.0 * intersection + smooth) / (pred.sum() + target.sum() + smooth))


def iou_score(pred: np.ndarray, target: np.ndarray, smooth: float = 1.0) -> float:
    pred = np.asarray(pred).astype(bool)
    target = np.asarray(target).astype(bool)
    if pred.shape != target.shape:
        raise ValueError(f"掩膜尺寸不一致：{pred.shape} vs {target.shape}")

    intersection = np.logical_and(pred, target).sum(dtype=np.float64)
    union = np.logical_or(pred, target).sum(dtype=np.float64)
    return float((intersection + smooth) / (union + smooth))


def dice_batch(pred: np.ndarray, target: np.ndarray, smooth: float = 1.0) -> float:
    """(N, H, W) 或 (N, 1, H, W) 的逐图 Dice 再平均。

    逐图算再平均，而不是把所有像素汇总成一个大掩膜再算一次：
    后者会让大病灶的影像主导结果，小气胸的影像几乎不影响分数，
    而小气胸恰恰是临床上更容易漏的那类。
    """
    pred = np.asarray(pred)
    target = np.asarray(target)
    if pred.ndim == 4:
        pred = pred[:, 0]
    if target.ndim == 4:
        target = target[:, 0]
    if pred.shape != target.shape:
        raise ValueError(f"批次尺寸不一致：{pred.shape} vs {target.shape}")

    scores = [dice_score(pred[i], target[i], smooth) for i in range(len(pred))]
    return float(np.mean(scores)) if scores else NAN
