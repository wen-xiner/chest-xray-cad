"""数据集索引、标签矩阵、采样器与缓存的回归测试。

这些用例只走纯逻辑路径（不读图片、不 import torch），所以没有 GPU 的机器上
也能全部跑过。torch 相关的 Dataset 只在训练机上验证，这里只验「缺 torch 时
报错是否清晰」。
"""

from __future__ import annotations

import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import dataset as ds  # noqa: E402
import dataset_meta as dm  # noqa: E402


def _entry(image: str, patient: int, labels: tuple[str, ...] = ()) -> dm.ImageEntry:
    return dm.ImageEntry(
        image_index=image,
        patient_id=patient,
        labels=frozenset(labels),
        view="PA",
        age=50,
        gender="M",
        width=1024,
        height=1024,
    )


class TestBuildClassificationSamples(unittest.TestCase):
    def setUp(self):
        self.entries = [
            _entry("a.png", 1, ("Effusion",)),
            _entry("b.png", 1),
            _entry("c.png", 2, ("Hernia",)),
            _entry("d.png", 3, ("Mass",)),
        ]
        self.split_map = {"a.png": "train", "b.png": "train", "c.png": "val", "d.png": "test"}
        self.paths = {name: Path(f"/data/{name}") for name in ("a.png", "b.png", "c.png")}

    def test_filters_by_split(self):
        samples, missing = ds.build_classification_samples(
            self.entries, self.split_map, "train", self.paths
        )
        self.assertEqual([s.image_id for s in samples], ["a.png", "b.png"])
        self.assertEqual(missing, [])

    def test_missing_file_reported_not_silently_dropped(self):
        """d.png 属于 test 但文件不存在，必须回报而不是静默少一条。"""
        samples, missing = ds.build_classification_samples(
            self.entries, self.split_map, "test", self.paths
        )
        self.assertEqual(samples, [])
        self.assertEqual(missing, ["d.png"])

    def test_labels_carried_over(self):
        samples, _ = ds.build_classification_samples(
            self.entries, self.split_map, "val", self.paths
        )
        self.assertEqual(len(samples[0].labels), 14)
        self.assertEqual(samples[0].labels[dm.LABEL_CODES.index("Hernia")], 1)


class TestBuildLabelMatrix(unittest.TestCase):
    def test_shape_and_values(self):
        samples = [
            ds.Sample("a.png", Path("a.png"), labels=tuple(1 if c == "Effusion" else 0 for c in dm.LABEL_CODES)),
            ds.Sample("b.png", Path("b.png"), labels=(0,) * 14),
        ]
        matrix = ds.build_label_matrix(samples)
        self.assertEqual(matrix.shape, (2, 14))
        self.assertEqual(matrix[0].sum(), 1)
        self.assertEqual(matrix[1].sum(), 0)

    def test_empty_returns_zero_rows(self):
        matrix = ds.build_label_matrix([])
        self.assertEqual(matrix.shape, (0, 14))


class TestComputeSampleWeights(unittest.TestCase):
    def test_weights_normalized(self):
        matrix = np.zeros((6, 14), dtype=np.float32)
        matrix[0, 13] = 1  # Hernia，稀有
        matrix[1:, 0] = 1  # 常见类
        weights = ds.compute_sample_weights(matrix)
        self.assertAlmostEqual(float(weights.sum()), 1.0, places=6)

    def test_rare_sample_weighted_higher(self):
        """含稀有类的样本权重应高于只含常见类的样本，否则过采样没意义。"""
        matrix = np.zeros((100, 14), dtype=np.float32)
        matrix[:, 0] = 1  # 常见类出现在全部样本
        matrix[0, 13] = 0
        matrix[0, 12] = 1
        matrix[0, 0] = 1
        matrix[99] = 0
        matrix[99, 13] = 1  # 只含最稀有的 Hernia

        weights = ds.compute_sample_weights(matrix)
        self.assertGreater(weights[99], weights[50])

    def test_capped_by_max_ratio(self):
        matrix = np.zeros((1000, 14), dtype=np.float32)
        matrix[:, 0] = 1
        matrix[0, 13] = 1
        weights = ds.compute_sample_weights(matrix, max_ratio=4.0)
        self.assertTrue(np.all(weights <= 4.0 / weights.sum() * 1.001))

    def test_empty_matrix(self):
        self.assertEqual(ds.compute_sample_weights(np.zeros((0, 14))).size, 0)


class TestAlternatingBatchSampler(unittest.TestCase):
    def setUp(self):
        self.sampler = ds.AlternatingBatchSampler(
            cls_count=40, seg_count=10, batch_size=4, ratio=(4, 1), seed=0
        )

    def test_batches_never_mix_datasets(self):
        """分类批不能混进分割索引：两者 target 尺寸不同，混批会在 collate 崩。"""
        for batch in self.sampler:
            self.assertEqual(len(batch), 4)
            is_cls = all(i < 40 for i in batch)
            is_seg = all(i >= 40 for i in batch)
            self.assertTrue(is_cls or is_seg, f"批次混了两个数据集：{batch}")

    def test_seg_indices_are_offset(self):
        seen = {i for batch in self.sampler for i in batch if i >= 40}
        self.assertTrue(seen)
        self.assertTrue(all(40 <= i < 50 for i in seen))

    def test_ratio_respected(self):
        batches = list(self.sampler)
        seg_batches = sum(1 for b in batches if b[0] >= 40)
        cls_batches = len(batches) - seg_batches
        # 每轮 4 分类 + 1 分割，分割批数不应超过分类批数的四分之一
        self.assertLessEqual(seg_batches, max(1, cls_batches // 4) + 1)

    def test_no_duplicate_indices_within_epoch(self):
        flat = [i for batch in self.sampler for i in batch]
        self.assertEqual(len(flat), len(set(flat)))

    def test_reproducible_with_same_seed(self):
        other = ds.AlternatingBatchSampler(40, 10, 4, (4, 1), seed=0)
        self.assertEqual(list(self.sampler), list(other))

    def test_epoch_changes_order(self):
        first = list(self.sampler)
        self.sampler.set_epoch(1)
        second = list(self.sampler)
        self.assertNotEqual(first, second)

    def test_no_segmentation_samples(self):
        sampler = ds.AlternatingBatchSampler(cls_count=8, seg_count=0, batch_size=4)
        batches = list(sampler)
        self.assertEqual(len(batches), 2)
        self.assertTrue(all(i < 8 for b in batches for i in b))

    def test_invalid_batch_size(self):
        with self.assertRaises(ValueError):
            ds.AlternatingBatchSampler(10, 0, 0)


class TestRleMask(unittest.TestCase):
    """SIIM-ACR 的掩膜是 RLE 编码，不是图片。

    这里最容易错的是行优先 / 列优先：错了之后掩膜整体转置，Dice 会低得
    莫名其妙但不报任何错，所以必须用小尺寸手算样例钉死。
    """

    def test_empty_is_minus_one(self):
        mask = ds.decode_rle("-1", 3, 3)
        self.assertEqual(mask.shape, (3, 3))
        self.assertFalse(mask.any())

    def test_column_major_decoding(self):
        """3×3 图上 "1 3" 表示列优先的前三个像素为真，也就是第一列。"""
        mask = ds.decode_rle("1 3", 3, 3)
        np.testing.assert_array_equal(mask[:, 0], [True, True, True])
        self.assertFalse(mask[:, 1].any())
        self.assertFalse(mask[:, 2].any())

    def test_multiple_runs(self):
        # 列优先：第 1 个像素 + 第 5-6 个像素
        mask = ds.decode_rle("1 1 5 2", 3, 3)
        flat = mask.reshape(-1, order="F")
        self.assertTrue(flat[0])
        self.assertFalse(flat[1])
        self.assertTrue(flat[4] and flat[5])

    def test_round_trip(self):
        rng = np.random.default_rng(0)
        for _ in range(10):
            mask = rng.random((8, 8)) > 0.7
            encoded = ds.encode_rle(mask)
            np.testing.assert_array_equal(ds.decode_rle(encoded, 8, 8), mask)

    def test_round_trip_empty(self):
        empty = np.zeros((4, 4), dtype=bool)
        self.assertEqual(ds.encode_rle(empty), "-1")
        self.assertFalse(ds.decode_rle("-1", 4, 4).any())

    def test_out_of_bounds_raises(self):
        with self.assertRaises(ValueError):
            ds.decode_rle("9 9", 3, 3)

    def test_odd_length_raises(self):
        with self.assertRaises(ValueError):
            ds.decode_rle("1 2 3", 3, 3)

    def test_merge_multiple_runs(self):
        """同一张影像多行 RLE 要合并，只取第一行会漏掉其余病灶。"""
        merged = ds.merge_rle(["1 1", "5 1"], 3, 3)
        flat = merged.reshape(-1, order="F")
        self.assertTrue(flat[0] and flat[4])

    def test_load_rle_csv_groups_rows(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "train-rle.csv"
            path.write_text(
                "ImageId,EncodedPixels\n"
                "uid_a,-1\n"
                "uid_b,1 3\n"
                "uid_b,10 2\n",
                encoding="utf-8",
            )
            mapping = ds.load_seg_rle(path)
        self.assertEqual(mapping["uid_a"], ["-1"])
        self.assertEqual(mapping["uid_b"], ["1 3", "10 2"])

    def test_load_rle_csv_rejects_wrong_header(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "bad.csv"
            path.write_text("id,mask\nx,1 2\n", encoding="utf-8")
            with self.assertRaises(ValueError):
                ds.load_seg_rle(path)


class TestTorchGuard(unittest.TestCase):
    @unittest.skipIf(ds.HAS_TORCH, "本机已装 torch，跳过缺失校验")
    def test_dataset_raises_clear_error_without_torch(self):
        """没有 torch 时的报错必须说清缺什么、去哪装，而不是 NameError。"""
        with self.assertRaises(RuntimeError) as ctx:
            ds.ChestXray14Dataset([])
        self.assertIn("torch", str(ctx.exception))


class TestCacheBuilder(unittest.TestCase):
    def test_build_and_skip_existing(self):
        from PIL import Image

        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "src"
            src.mkdir()
            for name in ("00000001_000.png", "00000002_000.png"):
                Image.new("L", (1024, 1024), color=90).save(src / name)

            out = Path(tmp) / "cache"
            paths = sorted(src.glob("*.png"))
            self.assertEqual(ds.build_image_cache(paths, out, 224), 2)
            self.assertEqual(len(list(out.glob("*.png"))), 2)

            # 已存在时默认跳过
            self.assertEqual(ds.build_image_cache(paths, out, 224), 0)
            # 强制覆盖才重写
            self.assertEqual(ds.build_image_cache(paths, out, 224, overwrite=True), 2)

            with Image.open(out / "00000001_000.png") as cached:
                self.assertEqual(cached.size, (224, 224))
                self.assertEqual(cached.mode, "L")


if __name__ == "__main__":
    unittest.main()
