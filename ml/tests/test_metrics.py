"""指标实现的回归测试。

AUC 是自己手写的（本机装不了 sklearn），所以必须用能人工验算的小样本钉死，
否则指标算错会让整篇论文的数字不可信。装了 sklearn 的机器上会额外对拍一遍。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import metrics  # noqa: E402

try:  # pragma: no cover - 训练机上才有
    from sklearn.metrics import roc_auc_score

    HAS_SKLEARN = True
except ImportError:  # pragma: no cover
    HAS_SKLEARN = False


class TestRocAuc(unittest.TestCase):
    def test_perfect_separation(self):
        self.assertAlmostEqual(metrics.roc_auc([0, 0, 1, 1], [0.1, 0.2, 0.8, 0.9]), 1.0)

    def test_reversed_is_zero(self):
        self.assertAlmostEqual(metrics.roc_auc([0, 0, 1, 1], [0.9, 0.8, 0.2, 0.1]), 0.0)

    def test_hand_computed_case(self):
        # 正例 0.35 / 0.8，负例 0.1 / 0.4：3 对正确、1 对错误 → 0.75
        self.assertAlmostEqual(metrics.roc_auc([0, 0, 1, 1], [0.1, 0.4, 0.35, 0.8]), 0.75)

    def test_all_ties_is_half(self):
        """全部并列时应该是 0.5。直接 argsort 编号的实现会给出 1.0。"""
        self.assertAlmostEqual(metrics.roc_auc([0, 0, 1, 1], [0.5, 0.5, 0.5, 0.5]), 0.5)

    def test_partial_ties(self):
        # 正例 0.5 / 0.9，负例 0.5 / 0.7 → 对：0.5vs0.5(0.5) + 0.9vs0.5 + 0.9vs0.7 = 2.5/4
        self.assertAlmostEqual(metrics.roc_auc([0, 0, 1, 1], [0.5, 0.7, 0.5, 0.9]), 0.625)

    def test_order_independent(self):
        """打乱输入顺序结果不变，否则说明用了不稳定排序编号。"""
        y_true = [0, 1, 0, 1, 1, 0]
        y_score = [0.2, 0.5, 0.6, 0.7, 0.7, 0.1]
        base = metrics.roc_auc(y_true, y_score)
        for seed in range(5):
            idx = np.random.default_rng(seed).permutation(len(y_true))
            self.assertAlmostEqual(
                metrics.roc_auc(np.array(y_true)[idx], np.array(y_score)[idx]), base
            )

    def test_single_class_returns_nan(self):
        """只有一类样本时 AUC 未定义，必须返回 nan 而不是 0.5。

        用 0.5 冒充会让宏平均看起来正常，掩盖「验证集里该类没有正例」。
        """
        self.assertTrue(np.isnan(metrics.roc_auc([0, 0, 0], [0.1, 0.2, 0.3])))
        self.assertTrue(np.isnan(metrics.roc_auc([1, 1], [0.4, 0.9])))

    def test_length_mismatch_raises(self):
        with self.assertRaises(ValueError):
            metrics.roc_auc([0, 1], [0.2])

    @unittest.skipUnless(HAS_SKLEARN, "未安装 sklearn，跳过对拍")
    def test_matches_sklearn(self):  # pragma: no cover
        rng = np.random.default_rng(0)
        for _ in range(20):
            n = rng.integers(20, 200)
            y_true = rng.integers(0, 2, n)
            if y_true.min() == y_true.max():
                continue
            y_score = rng.random(n)
            self.assertAlmostEqual(
                metrics.roc_auc(y_true, y_score), roc_auc_score(y_true, y_score), places=10
            )


class TestSensitivitySpecificity(unittest.TestCase):
    def test_basic(self):
        sens, spec = metrics.sensitivity_specificity(
            [0, 0, 1, 1], [0.2, 0.6, 0.4, 0.9], threshold=0.5
        )
        self.assertAlmostEqual(sens, 0.5)   # 正例里只有一个过线
        self.assertAlmostEqual(spec, 0.5)   # 负例里也只有一个过线

    def test_all_positive_prediction(self):
        sens, spec = metrics.sensitivity_specificity([0, 1], [0.9, 0.9], threshold=0.1)
        self.assertAlmostEqual(sens, 1.0)
        self.assertAlmostEqual(spec, 0.0)


class TestMacroAuc(unittest.TestCase):
    def test_macro_skips_nan_columns(self):
        y_true = np.array([[0, 0], [0, 0], [1, 0], [1, 0]], dtype=float)
        y_score = np.array([[0.1, 0.1], [0.2, 0.2], [0.8, 0.3], [0.9, 0.4]])
        macro, per_class = metrics.macro_auc(y_true, y_score, codes=("a", "b"))
        self.assertAlmostEqual(per_class["a"], 1.0)
        self.assertTrue(np.isnan(per_class["b"]))  # 第二列全 0，AUC 未定义
        self.assertAlmostEqual(macro, 1.0)  # 宏平均只看有效的列

    def test_shape_mismatch_raises(self):
        with self.assertRaises(ValueError):
            metrics.macro_auc(np.zeros((2, 2)), np.zeros((2, 3)))


class TestBootstrap(unittest.TestCase):
    def test_ci_brackets_point_estimate(self):
        rng = np.random.default_rng(1)
        y_true = rng.integers(0, 2, 500)
        y_score = np.where(y_true == 1, rng.normal(0.7, 0.2, 500), rng.normal(0.3, 0.2, 500))
        low, high = metrics.bootstrap_auc_ci(y_true, y_score, n_boot=500)
        point = metrics.roc_auc(y_true, y_score)
        self.assertLessEqual(low, point)
        self.assertGreaterEqual(high, point)

    def test_reproducible(self):
        y_true = [0, 1, 0, 1, 1, 0, 0, 1]
        y_score = [0.1, 0.9, 0.3, 0.7, 0.6, 0.2, 0.4, 0.8]
        self.assertEqual(
            metrics.bootstrap_auc_ci(y_true, y_score, n_boot=100),
            metrics.bootstrap_auc_ci(y_true, y_score, n_boot=100),
        )


class TestSegmentationMetrics(unittest.TestCase):
    """Dice / IoU 的手算用例。

    分割指标是「错了不报错只降分」的典型，尤其是空掩膜的口径：
    SIIM-ACR 里阴性样本占 78%，空对空必须记 1 分而不是 0 分，
    否则模型把阴性全判对也拿不到分，指标失去意义。
    """

    def test_perfect_overlap(self):
        mask = np.array([[1, 0], [0, 0]], dtype=bool)
        self.assertAlmostEqual(metrics.dice_score(mask, mask), 1.0)

    def test_partial_overlap_hand_computed(self):
        pred = np.array([[1, 1], [0, 0]], dtype=bool)
        target = np.array([[1, 0], [0, 0]], dtype=bool)
        # 交集 1，Dice = (2×1+1)/(2+1+1) = 0.75
        self.assertAlmostEqual(metrics.dice_score(pred, target), 0.75)

    def test_both_empty_is_one(self):
        empty = np.zeros((4, 4), dtype=bool)
        self.assertAlmostEqual(metrics.dice_score(empty, empty), 1.0)
        self.assertAlmostEqual(metrics.iou_score(empty, empty), 1.0)

    def test_disjoint(self):
        pred = np.ones((2, 2), dtype=bool)
        target = np.zeros((2, 2), dtype=bool)
        self.assertAlmostEqual(metrics.dice_score(pred, target), 0.2)  # (0+1)/(4+0+1)
        self.assertAlmostEqual(metrics.iou_score(pred, target), 0.2)   # (0+1)/(4+0+1)

    def test_shape_mismatch_raises(self):
        with self.assertRaises(ValueError):
            metrics.dice_score(np.zeros((2, 2), bool), np.zeros((3, 3), bool))

    def test_iou_hand_computed(self):
        pred = np.array([[1, 1], [1, 0]], dtype=bool)   # 3 个真
        target = np.array([[1, 0], [0, 1]], dtype=bool) # 2 个真
        # 交集 1（左上角），并集 3+2-1=4
        # 默认 smooth=1：(1+1)/(4+1) = 0.4 —— 这是训练/评测实际用的口径
        self.assertAlmostEqual(metrics.iou_score(pred, target), 0.4, places=6)
        # smooth=0 的纯数学口径 = 0.25，两种口径都要能对上
        self.assertAlmostEqual(metrics.iou_score(pred, target, smooth=0.0), 0.25, places=6)

    def test_batch_averages_per_image(self):
        """逐图平均而非像素汇总：大病灶不能主导结果。

        两张图：第一张完全重合（Dice 1.0），第二张部分重合（Dice 0.75），
        平均应为 0.875。若按像素汇总，第二张图会被第一张稀释掉差异。
        """
        target = np.stack([np.array([[1, 0], [0, 0]], bool)] * 2)
        pred = np.stack(
            [np.array([[1, 0], [0, 0]], bool), np.array([[1, 1], [0, 0]], bool)]
        )
        self.assertAlmostEqual(metrics.dice_batch(pred, target), 0.875, places=6)

    def test_batch_accepts_channel_dim(self):
        """(N,1,H,W) 的四维输入（训练输出原样）也要能直接算。"""
        pred = np.zeros((2, 1, 2, 2), dtype=bool)
        target = np.zeros((2, 1, 2, 2), dtype=bool)
        self.assertAlmostEqual(metrics.dice_batch(pred, target), 1.0)


class TestFindBestThreshold(unittest.TestCase):
    def test_separable_data(self):
        threshold, sens, spec = metrics.find_best_threshold(
            [0, 0, 1, 1], [0.1, 0.2, 0.8, 0.9]
        )
        self.assertEqual((sens, spec), (1.0, 1.0))
        self.assertTrue(0.2 <= threshold <= 0.8)

    def test_single_class_returns_default(self):
        threshold, sens, _ = metrics.find_best_threshold([0, 0], [0.1, 0.2])
        self.assertEqual(threshold, 0.5)
        self.assertTrue(np.isnan(sens))


if __name__ == "__main__":
    unittest.main()
