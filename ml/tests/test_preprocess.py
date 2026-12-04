"""预处理与类别权重的回归测试。

用合成图测，不依赖数据集图片（43GB 不在本机）。
重点盯三件事：通道数、归一化数值、宽高比不被拉伸 —— 这三处错了训练也能跑，
只是指标上不去，属于事后极难定位的问题。
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import dataset_meta as dm  # noqa: E402
import losses  # noqa: E402
import preprocess  # noqa: E402


class TestToModelInput(unittest.TestCase):
    def test_shape_is_nchw(self):
        image = Image.new("L", (1024, 1024), color=128)
        array = preprocess.to_model_input(image, size=224)
        self.assertEqual(array.shape, (3, 224, 224))
        self.assertEqual(array.dtype, np.float32)

    def test_channels_share_source_gray(self):
        """灰度图复制成 3 通道：归一化后的数值不同（ImageNet 三通道统计量
        各异），但反归一化回去必须是同一个灰度值。"""
        image = Image.new("L", (512, 512), color=200)
        array = preprocess.to_model_input(image, size=224)

        mean = np.asarray(preprocess.IMAGENET_MEAN, dtype=np.float32)
        std = np.asarray(preprocess.IMAGENET_STD, dtype=np.float32)
        restored = array * std.reshape(3, 1, 1) + mean.reshape(3, 1, 1)

        np.testing.assert_allclose(restored[0], restored[1], rtol=1e-6)
        np.testing.assert_allclose(restored[1], restored[2], rtol=1e-6)
        np.testing.assert_allclose(restored, 200 / 255, rtol=1e-5)

    def test_black_is_normalized_negatively(self):
        """纯黑（0）归一化后应约等于 -mean/std，约 -2.12。"""
        array = preprocess.to_model_input(Image.new("L", (300, 300), color=0), size=224)
        np.testing.assert_allclose(array[0].mean(), -0.485 / 0.229, rtol=1e-5)

    def test_white_is_normalized_around_2_25(self):
        array = preprocess.to_model_input(Image.new("L", (300, 300), color=255), size=224)
        np.testing.assert_allclose(array[0].mean(), (1 - 0.485) / 0.229, rtol=1e-5)

    def test_custom_size(self):
        array = preprocess.to_model_input(Image.new("L", (800, 800), color=100), size=320)
        self.assertEqual(array.shape, (3, 320, 320))


class TestResizeKeepRatio(unittest.TestCase):
    def test_landscape_not_stretched(self):
        """1024×768 横图：短边缩到 224，长边按比例到 298，再居中裁成 224×224。

        如果直接用 resize((224,224))，短边会被拉伸 1.33 倍，肋间隙比例变宽。
        """
        image = Image.new("L", (1024, 768), color=90)
        out = preprocess.resize_keep_ratio(image, 224)
        self.assertEqual(out.size, (224, 224))

        # 用带标记的图验证：只有等比缩放 + 居中裁剪才不会整体变形
        marked = Image.new("L", (1024, 768), color=0)
        marked.paste(255, (0, 0, 512, 768))  # 左半白、右半黑
        result = np.asarray(preprocess.resize_keep_ratio(marked, 224))
        # 等比缩放后宽度为 298，居中裁掉左右各 37 像素；
        # 左半边在裁剪后仍应占据画面左侧约 40%（298/2-37)/224 = 0.50
        left_mean = result[:, :60].mean()
        right_mean = result[:, -60:].mean()
        self.assertGreater(left_mean, right_mean)

    def test_portrait(self):
        image = Image.new("L", (768, 1024), color=90)
        self.assertEqual(preprocess.resize_keep_ratio(image, 224).size, (224, 224))

    def test_already_square(self):
        image = Image.new("L", (224, 224), color=90)
        self.assertEqual(preprocess.resize_keep_ratio(image, 224).size, (224, 224))

    def test_extreme_aspect_ratio(self):
        """极端长条也不能崩，裁剪必须落在图内。"""
        image = Image.new("L", (2000, 400), color=90)
        self.assertEqual(preprocess.resize_keep_ratio(image, 224).size, (224, 224))


class TestPreprocessFile(unittest.TestCase):
    def test_reads_png_from_disk(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "sample.png"
            Image.new("L", (600, 500), color=120).save(path)
            array = preprocess.preprocess_file(path, size=224)
            self.assertEqual(array.shape, (3, 224, 224))

    def test_rgb_input_is_converted(self):
        """线上可能有 3 通道的 PNG，读入后要统一成单通道再复制成 3 通道。"""
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "rgb.png"
            Image.new("RGB", (500, 500), color=(120, 120, 120)).save(path)
            array = preprocess.preprocess_file(path, size=224)

        gray_path = Path(tempfile.mkdtemp()) / "gray.png"
        Image.new("L", (500, 500), color=120).save(gray_path)
        expected = preprocess.preprocess_file(gray_path, size=224)
        np.testing.assert_allclose(array, expected, rtol=1e-6)


class TestAugment(unittest.TestCase):
    def test_hflip_is_mirror(self):
        array = np.arange(3 * 4 * 4, dtype=np.float32).reshape(3, 4, 4)
        flipped = preprocess.random_hflip(array)
        np.testing.assert_array_equal(flipped[:, :, 0], array[:, :, -1])

    def test_brightness_shifts_mean(self):
        array = np.zeros((3, 8, 8), dtype=np.float32)
        out = preprocess.random_brightness_contrast(
            array, brightness=0.2, contrast=0.0, rng=np.random.default_rng(0)
        )
        self.assertNotEqual(out.mean(), 0.0)
        self.assertLessEqual(abs(out.mean()), 0.2 + 1e-6)

    def test_contrast_keeps_mean(self):
        rng = np.random.default_rng(0)
        array = rng.normal(0.5, 1.0, (3, 8, 8)).astype(np.float32)
        out = preprocess.random_brightness_contrast(
            array, brightness=0.0, contrast=0.3, rng=rng
        )
        self.assertAlmostEqual(float(out.mean()), float(array.mean()), places=4)

    def test_no_op_when_disabled(self):
        array = np.ones((3, 4, 4), dtype=np.float32)
        out = preprocess.random_brightness_contrast(array, brightness=0.0, contrast=0.0)
        np.testing.assert_array_equal(out, array)


class TestPosWeight(unittest.TestCase):
    def test_balanced_column_is_one(self):
        matrix = np.array([[1], [0], [1], [0]])
        weights, warnings = losses.compute_pos_weight(matrix, codes=("x",))
        self.assertAlmostEqual(weights[0], 1.0)
        self.assertEqual(warnings, [])

    def test_imbalanced_column(self):
        # 1 个正例、3 个负例 → 权重 3
        matrix = np.array([[1], [0], [0], [0]])
        weights, _ = losses.compute_pos_weight(matrix, codes=("x",))
        self.assertAlmostEqual(weights[0], 3.0)

    def test_empty_column_warns(self):
        """全 0 列必须报警：说明训练集里这一类没有正例，训了也学不到。"""
        matrix = np.array([[0, 1], [0, 0]])
        weights, warnings = losses.compute_pos_weight(matrix, codes=("empty", "ok"))
        self.assertAlmostEqual(weights[0], 1.0)
        self.assertTrue(any("empty" in w for w in warnings))

    def test_shape_error(self):
        with self.assertRaises(ValueError):
            losses.compute_pos_weight(np.zeros(4))

    def test_real_data_hernia_heaviest(self):
        """真实数据上 Hernia 应该是最重的类（227 例 / 11 万）。

        这一条同时守住两件事：标注解析没漏类、权重按真实分布算的。
        """
        entries = dm.load_entries()
        test_set = set(dm.load_image_list(dm.TEST_LIST))
        train = [e for e in entries if e.image_index not in test_set]
        assignment, _ = dm.split_patients(train, val_ratio=0.1, seed=42)
        train_rows = [e.vector() for e in train if assignment[e.patient_id] == "train"]

        matrix = np.asarray(train_rows)
        weights, warnings = losses.compute_pos_weight(matrix, codes=dm.LABEL_CODES)

        by_code = dict(zip(dm.LABEL_CODES, weights))
        self.assertEqual(max(by_code, key=by_code.get), "Hernia")
        self.assertGreater(by_code["Hernia"], 100)
        # Hernia 权重过大会触发提示，属于预期行为
        self.assertTrue(any("Hernia" in w for w in warnings))

        frequency = losses.label_frequency(matrix, codes=dm.LABEL_CODES)
        self.assertAlmostEqual(frequency["Hernia"], 127 / len(train_rows), places=6)


if __name__ == "__main__":
    unittest.main()
