"""数据管线入口：核对标注表、按患者分层划分训练/验证集、输出分布报表。

这一步不需要 GPU、不需要 torch，也不下载一张图片 —— 只用 ml/datasets 下
四个几 MB 的标注文件。但它是后面所有实验的地基：
标签解析错一类、划分泄漏一个患者，训练出来的 AUC 就不可信，
而且这种错在训练日志里看不出来，只能靠这里的前置校验拦住。

用法（在仓库根目录）：
    backend/.venv/Scripts/python.exe ml/scripts/prepare_data.py
    backend/.venv/Scripts/python.exe ml/scripts/prepare_data.py --val-ratio 0.1 --seed 42
    backend/.venv/Scripts/python.exe ml/scripts/prepare_data.py --skip-verify   # 换了数据集版本时才用

产物：
    ml/datasets/patient_splits.json   患者级划分清单（入版本库，保证可复现）
    ml/data/data_stats.json           分布报表（不入版本库，供论文取数）

⚠️ 一定要用仓库自带的 backend/.venv 跑：本脚本要 import backend 的标签定义，
   而那台机器的 pip 直连 PyPI 会被 403 拦掉，装不了新包。
"""

from __future__ import annotations

import argparse
import json
import sys
from collections import defaultdict
from pathlib import Path

import dataset_meta as dm

if hasattr(sys.stdout, "reconfigure"):
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")

# 官方数字，来自 2026-12-04 对标注表的实测核对（见交接说明第五节）。
# 一旦对不上就说明标注文件被换过版本，后面的划分和指标全部作废。
EXPECTED = {
    "total_images": 112_120,
    "total_patients": 30_805,
    "train_val_images": 86_524,
    "test_images": 25_596,
    "no_finding": 60_361,
    "hernia_train_val": 141,
    "hernia_test": 86,
    "bbox_rows": 984,
    "bbox_images": 880,
    "bbox_classes": 8,
}


def _check(name: str, actual, expected, problems: list[str]) -> None:
    if actual != expected:
        problems.append(f"{name}: 期望 {expected}，实际 {actual}")


def verify_sources(entries: list[dm.ImageEntry], report: dm.LoadReport) -> list[str]:
    """核对标注表与交接说明记录的官方数字是否一致。"""
    problems: list[str] = []

    test_images = dm.load_image_list(dm.TEST_LIST)
    train_val_images = dm.load_image_list(dm.TRAIN_VAL_LIST)

    _check("影像总数", len(entries), EXPECTED["total_images"], problems)
    _check("患者总数", len({e.patient_id for e in entries}), EXPECTED["total_patients"], problems)
    _check("normal(No Finding) 数", report.normal_count, EXPECTED["no_finding"], problems)
    _check("官方 test_list 行数", len(test_images), EXPECTED["test_images"], problems)
    _check("官方 train_val_list 行数", len(train_val_images), EXPECTED["train_val_images"], problems)

    # 官方划分的零重叠：影像级和患者级都要查，影像不重叠但患者重叠同样会泄漏
    overlap_images = set(test_images) & set(train_val_images)
    if overlap_images:
        problems.append(f"官方划分影像级重叠 {len(overlap_images)} 张，例如 {sorted(overlap_images)[:3]}")

    patient_of = {e.image_index: e.patient_id for e in entries}
    test_patients = {patient_of[i] for i in test_images if i in patient_of}
    train_val_patients = {patient_of[i] for i in train_val_images if i in patient_of}
    overlap_patients = test_patients & train_val_patients
    if overlap_patients:
        problems.append(f"官方划分患者级重叠 {len(overlap_patients)} 名")

    # 列表里出现标注表中查不到的影像，说明表与清单不同版本
    missing = [i for i in test_images + train_val_images if i not in patient_of]
    if missing:
        problems.append(f"划分清单里有 {len(missing)} 张影像在标注表中查不到，例如 {missing[:3]}")

    # 两个标签坑的回归：未知标签数必须为 0，否则别名或下划线写法又变了
    if report.unknown_labels:
        detail = dict(report.unknown_labels)
        problems.append(f"存在无法识别的标签写法：{detail}")

    # 边界框：984 条 / 880 张 / 8 类；Infiltrate 归一到 Infiltration 后仍是 8 类
    bboxes = dm.load_bboxes()
    _check("边界框条数", sum(len(v) for v in bboxes.values()), EXPECTED["bbox_rows"], problems)
    _check("边界框覆盖影像数", len(bboxes), EXPECTED["bbox_images"], problems)
    _check(
        "边界框类别数",
        len({b.label for v in bboxes.values() for b in v}),
        EXPECTED["bbox_classes"],
        problems,
    )

    # Infiltration 在框标注里的条数必须 > 0，否则说明别名归一没生效
    infiltrate_rows = sum(
        1 for v in bboxes.values() for b in v if b.label == "Infiltration"
    )
    if infiltrate_rows == 0:
        problems.append("边界框里 Infiltration 为 0 条，Infiltrate 别名归一可能失效")

    return problems


def print_distribution(rows: dict[str, dict[str, int]]) -> None:
    header = f"{'类别':<20}{'train':>8}{'val':>8}{'test':>8}{'合计':>8}{'占比':>9}"
    print(header)
    print("-" * len(header))
    total_all = rows["__total__"]["train"] + rows["__total__"]["val"] + rows["__total__"]["test"]
    for code in dm.LABEL_CODES:
        cell = rows[code]
        subtotal = cell["train"] + cell["val"] + cell["test"]
        ratio = subtotal / total_all if total_all else 0.0
        print(
            f"{code:<20}{cell['train']:>8}{cell['val']:>8}{cell['test']:>8}"
            f"{subtotal:>8}{ratio:>8.2%}"
        )
    print("-" * len(header))
    normal = rows["__normal__"]
    total_cell = rows["__total__"]
    print(
        f"{'No Finding(全0)':<20}{normal['train']:>8}{normal['val']:>8}{normal['test']:>8}"
        f"{normal['train'] + normal['val'] + normal['test']:>8}"
        f"{(normal['train'] + normal['val'] + normal['test']) / total_all:>8.2%}"
    )
    print(
        f"{'影像数':<20}{total_cell['train']:>8}{total_cell['val']:>8}{total_cell['test']:>8}"
        f"{total_all:>8}"
    )


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ChestX-ray14 数据核对与患者级划分")
    parser.add_argument("--val-ratio", type=float, default=0.1, help="验证集比例（默认 0.1）")
    parser.add_argument("--seed", type=int, default=42, help="划分随机种子（默认 42）")
    parser.add_argument("--skip-verify", action="store_true", help="跳过官方数字核对")
    parser.add_argument("--stats-out", type=Path, default=dm.ML_ROOT / "data" / "data_stats.json")
    args = parser.parse_args(argv)

    report = dm.LoadReport()
    entries = dm.load_entries(report=report)
    print(f"已读取标注表：{len(entries)} 张影像 / {len({e.patient_id for e in entries})} 名患者")

    if args.skip_verify:
        print("⚠️ 已跳过官方数字核对，本次结果不能作为可复现证据")
    else:
        problems = verify_sources(entries, report)
        if problems:
            print("\n✗ 标注表与预期不符，先别往下走：")
            for item in problems:
                print(f"  - {item}")
            return 1
        print("✓ 官方数字核对通过（影像数、患者数、划分零重叠、No Finding、边界框、标签别名）")

    # 只在 train_val 的内部切 train/val，官方 test 保持冻结
    test_images = dm.load_image_list(dm.TEST_LIST)
    test_set = set(test_images)
    train_val_entries = [e for e in entries if e.image_index not in test_set]

    assignment, moved = dm.split_patients(
        train_val_entries, val_ratio=args.val_ratio, seed=args.seed
    )

    train_patients = {p for p, s in assignment.items() if s == "train"}
    val_patients = {p for p, s in assignment.items() if s == "val"}
    leaked = train_patients & val_patients
    if leaked:  # 理论上不可能，但划分逻辑改错时这一条最救命
        print(f"✗ 患者级泄漏 {len(leaked)} 名，划分逻辑有问题")
        return 1

    splits = dm.resolve_image_splits(entries, assignment, test_images)
    rows = dm.label_distribution(entries, splits)

    path = dm.save_patient_splits(
        assignment, train_val_entries, args.val_ratio, args.seed, moved
    )

    if not args.skip_verify:
        hernia = rows["Hernia"]
        problems: list[str] = []
        _check("Hernia(train_val)", hernia["train"] + hernia["val"], EXPECTED["hernia_train_val"], problems)
        _check("Hernia(test)", hernia["test"], EXPECTED["hernia_test"], problems)
        if problems:
            print("\n✗ 划分后的类别分布与预期不符：")
            for item in problems:
                print(f"  - {item}")
            return 1

    print(f"\n划分完成：{len(train_patients)} 名患者 → train，{len(val_patients)} 名患者 → val")
    if moved:
        print(f"其中 {len(moved)} 名患者为稀有类保底从训练侧搬入验证侧")
    print(f"清单已写入 {path.relative_to(dm.REPO_ROOT)}（seed={args.seed}，val_ratio={args.val_ratio}）\n")
    print_distribution(rows)

    actual_ratio = rows["__total__"]["val"] / (rows["__total__"]["train"] + rows["__total__"]["val"])
    print(f"\n实际验证集比例 {actual_ratio:.4f}（目标 {args.val_ratio}）")

    # 验证集里某类一个正例都没有，该类 AUC 就算不出来，必须提前提示
    empty_in_val = [c for c in dm.LABEL_CODES if rows[c]["val"] == 0]
    if empty_in_val:
        print(f"⚠️ 以下类别在验证集里没有正例，AUC 无法计算：{empty_in_val}")

    args.stats_out.parent.mkdir(parents=True, exist_ok=True)
    args.stats_out.write_text(
        json.dumps(
            {
                "generated_by": "ml/scripts/prepare_data.py",
                "seed": args.seed,
                "val_ratio": args.val_ratio,
                "distribution": rows,
                "val_empty_labels": empty_in_val,
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(f"分布报表已写入 {args.stats_out.relative_to(dm.REPO_ROOT)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
