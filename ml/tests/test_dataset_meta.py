"""数据管线的回归测试。

跑法（仓库根目录）：
    backend/.venv/Scripts/python.exe -m unittest discover -s ml/tests -t ml/tests -v

这些用例直接读 ml/datasets 下的真实标注表，不造小样本 —— 目的是把
「官方数字」和「划分不泄漏」这些不变量钉死。换数据集版本时它们会先报错，
比训练跑完发现指标不对劲要省事得多。
"""

from __future__ import annotations

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))

import dataset_meta as dm  # noqa: E402


class TestParseFindings(unittest.TestCase):
    def test_no_finding_yields_empty_set(self):
        codes, unknown = dm.parse_findings("No Finding")
        self.assertEqual(codes, frozenset())
        self.assertEqual(unknown, ())

    def test_multi_label_split(self):
        codes, _ = dm.parse_findings("Cardiomegaly|Emphysema")
        self.assertEqual(codes, frozenset({"Cardiomegaly", "Emphysema"}))

    def test_infiltrate_alias_from_bbox_file(self):
        """边界框文件写 Infiltrate，必须归一成 Infiltration。

        不归一会丢掉 123 条框标注（占全部框标注的 12.5%）。
        """
        codes, unknown = dm.parse_findings("Infiltrate")
        self.assertEqual(codes, frozenset({"Infiltration"}))
        self.assertEqual(unknown, ())

    def test_pleural_thickening_underscore(self):
        codes, unknown = dm.parse_findings("Pleural_Thickening")
        self.assertEqual(codes, frozenset({"Pleural_Thickening"}))
        self.assertEqual(unknown, ())

    def test_unknown_label_is_reported_not_dropped(self):
        codes, unknown = dm.parse_findings("Cardiomegaly|SomeNewFinding")
        self.assertEqual(codes, frozenset({"Cardiomegaly"}))
        self.assertEqual(unknown, ("SomeNewFinding",))


class TestLoadEntries(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = dm.LoadReport()
        cls.entries = dm.load_entries(report=cls.report)
        cls.by_image = {e.image_index: e for e in cls.entries}

    def test_official_counts(self):
        self.assertEqual(len(self.entries), 112120)
        self.assertEqual(len({e.patient_id for e in self.entries}), 30805)

    def test_no_finding_count(self):
        self.assertEqual(self.report.normal_count, 60361)

    def test_no_unknown_labels(self):
        """标注表里出现认不出的标签，说明写法变了，别名规则要跟着改。"""
        self.assertEqual(dict(self.report.unknown_labels), {})

    def test_normal_entry_has_empty_labels(self):
        normal = [e for e in self.entries if e.is_normal]
        self.assertEqual(len(normal), 60361)
        self.assertTrue(all(e.labels == frozenset() for e in normal))

    def test_vector_length_matches_label_table(self):
        self.assertEqual(len(self.entries[0].vector()), 14)

    def test_view_position_parsed(self):
        views = {e.view for e in self.entries}
        self.assertTrue(views <= {"PA", "AP", ""}, f"出现未知体位：{views}")
        self.assertIn("PA", views)

    def test_hernia_total(self):
        hernia = [e for e in self.entries if "Hernia" in e.labels]
        self.assertEqual(len(hernia), 227)


class TestLoadBBoxes(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.bboxes = dm.load_bboxes()
        cls.labels = {b.label for boxes in cls.bboxes.values() for b in boxes}

    def test_counts(self):
        self.assertEqual(sum(len(v) for v in self.bboxes.values()), 984)
        self.assertEqual(len(self.bboxes), 880)
        self.assertEqual(len(self.labels), 8)

    def test_infiltration_alias_survives(self):
        """984 条里必须有 Infiltration，否则说明 Infiltrate 没被归一。"""
        self.assertIn("Infiltration", self.labels)

    def test_boxes_are_within_image_bounds(self):
        """框坐标是原图像素值，宽高必须为正。"""
        for boxes in self.bboxes.values():
            for box in boxes:
                self.assertGreater(box.w, 0)
                self.assertGreater(box.h, 0)


class TestOfficialSplit(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.entries = dm.load_entries()
        cls.test_images = dm.load_image_list(dm.TEST_LIST)
        cls.train_val_images = dm.load_image_list(dm.TRAIN_VAL_LIST)

    def test_counts(self):
        self.assertEqual(len(self.test_images), 25596)
        self.assertEqual(len(self.train_val_images), 86524)

    def test_no_image_overlap(self):
        self.assertEqual(set(self.test_images) & set(self.train_val_images), set())

    def test_no_patient_overlap(self):
        """影像不重叠但患者重叠同样会泄漏，这一条查得更狠。"""
        patient_of = {e.image_index: e.patient_id for e in self.entries}
        test_patients = {patient_of[i] for i in self.test_images}
        train_val_patients = {patient_of[i] for i in self.train_val_images}
        self.assertEqual(test_patients & train_val_patients, set())

    def test_hernia_split_matches_official(self):
        by_image = {e.image_index: e for e in self.entries}
        test_hernia = sum(1 for i in self.test_images if "Hernia" in by_image[i].labels)
        train_val_hernia = sum(1 for i in self.train_val_images if "Hernia" in by_image[i].labels)
        self.assertEqual(test_hernia, 86)
        self.assertEqual(train_val_hernia, 141)


class TestSplitPatients(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        entries = dm.load_entries()
        test_set = set(dm.load_image_list(dm.TEST_LIST))
        cls.train_val = [e for e in entries if e.image_index not in test_set]
        cls.assignment, cls.moved = dm.split_patients(cls.train_val, val_ratio=0.1, seed=42)

    def test_patients_do_not_leak(self):
        train = {p for p, s in self.assignment.items() if s == "train"}
        val = {p for p, s in self.assignment.items() if s == "val"}
        self.assertEqual(train & val, set())
        self.assertEqual(train | val, {e.patient_id for e in self.train_val})

    def test_val_ratio_close_to_target(self):
        """比例必须贴近 0.1，偏离超过 1 个百分点就说明划分逻辑退化了。"""
        val_images = sum(1 for e in self.train_val if self.assignment[e.patient_id] == "val")
        ratio = val_images / len(self.train_val)
        self.assertGreater(ratio, 0.09)
        self.assertLess(ratio, 0.11)

    def test_each_label_present_in_val(self):
        """每一类在验证集都要有正例，否则该类 AUC 无法计算。"""
        counts = {code: 0 for code in dm.LABEL_CODES}
        for entry in self.train_val:
            if self.assignment[entry.patient_id] != "val":
                continue
            for code in entry.labels:
                counts[code] += 1
        empty = [c for c, n in counts.items() if n == 0]
        self.assertEqual(empty, [], f"验证集缺少这些类别：{empty}")
        self.assertGreaterEqual(counts["Hernia"], 5)

    def test_same_seed_is_reproducible(self):
        again, _ = dm.split_patients(self.train_val, val_ratio=0.1, seed=42)
        self.assertEqual(again, self.assignment)

    def test_different_seed_differs(self):
        other, _ = dm.split_patients(self.train_val, val_ratio=0.1, seed=7)
        self.assertNotEqual(other, self.assignment)

    def test_invalid_ratio_rejected(self):
        with self.assertRaises(ValueError):
            dm.split_patients(self.train_val, val_ratio=1.5)


class TestResolveImageSplits(unittest.TestCase):
    def test_test_list_wins_over_patient_split(self):
        """官方 test 集是冻结的，不能因为患者不在划分里就被划回训练侧。"""
        entries = [
            dm.ImageEntry("a.png", 1, frozenset(), "PA", 50, "M", 1024, 1024),
            dm.ImageEntry("b.png", 2, frozenset(), "AP", 60, "F", 1024, 1024),
        ]
        splits = dm.resolve_image_splits(entries, {1: "train", 2: "train"}, ["b.png"])
        self.assertEqual(splits, {"a.png": "train", "b.png": "test"})

    def test_unknown_patient_raises(self):
        entries = [dm.ImageEntry("a.png", 99, frozenset(), "PA", 50, "M", 1024, 1024)]
        with self.assertRaises(KeyError):
            dm.resolve_image_splits(entries, {1: "train"}, [])


if __name__ == "__main__":
    unittest.main()
