"""训练入口：共享编码器 + 分类/分割双任务，两阶段训练。

对应方案说明第八节（二）的两阶段路径：
  阶段 1  在 SIIM-ACR 上单独训分割分支，让解码器先学会输出形状合理的掩膜；
  阶段 2  把解码器接回共享编码器，两个数据集按 sampling_ratio 交替采样联合训练。

对照组（方案第十一节预留的降级与对照实验）靠命令行开关或改 config 实现，
不需要改代码：

    # 主实验：ResNet50 + U-Net 双任务
    python ml/scripts/train.py

    # 对照 1：ResNet50 单分类（隔离「双任务到底有没有帮忙」）
    python ml/scripts/train.py --no-seg --exp-name resnet50_cls_only

    # 对照 2：DenseNet-121 单分类（隔离「换骨干能涨多少」）
    python ml/scripts/train.py --encoder densenet121 --no-seg --exp-name densenet121_cls_only

先在训练机上跑一次结构自检，确认模型能前向反传、显存够用，再接真实数据：

    python ml/scripts/train.py --dry-run

产出：
    runs/<exp>/best.pt          最佳权重（分类按宏平均 AUC 选，纯分割实验按 Dice 选）
    runs/<exp>/last.pt          最后一轮，供断点续训
    runs/<exp>/metrics.json     全部指标 + 每类最佳阈值，供 export_onnx.py 与后端导入使用
    runs/<exp>/train.jsonl      逐轮日志

⚠️ 本机没有 torch 也没有 GPU，这个脚本只做了语法检查与结构审查，
   前向/反传的正确性必须在训练机上用 --dry-run 验证过再正式训练。
"""

from __future__ import annotations

import argparse
import json
import math
import random
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dataset as ds  # noqa: E402
import dataset_meta as dm  # noqa: E402
import losses as ls  # noqa: E402
import metrics as mt  # noqa: E402

if not ds.HAS_TORCH:
    raise SystemExit(
        "未安装 torch，训练无法进行。\n"
        "本机（无 GPU）只能做数据侧验证，请在有 GPU 的机器上执行：\n"
        "    pip install -r ml/requirements.txt\n"
        "    python ml/scripts/dataset.py --check\n"
        "    python ml/scripts/train.py --dry-run"
    )

import torch  # noqa: E402
import torch.nn.functional as F  # noqa: E402
from torch.utils.data import ConcatDataset, DataLoader  # noqa: E402

import models  # noqa: E402


# ---------------------------------------------------------------- 工具


def set_seed(seed: int, deterministic: bool = True) -> None:
    """固定所有随机源。

    deterministic=True 会关掉 cudnn 的自动算法选择，速度略降但结果可复现；
    论文里的数字要能复现，这个代价值得付。若某层不支持确定性实现会直接报错，
    那时再改成 False 并在论文里注明。
    """
    random.seed(seed)
    np.random.seed(seed)
    torch.manual_seed(seed)
    torch.cuda.manual_seed_all(seed)
    if deterministic:
        torch.backends.cudnn.deterministic = True
        torch.backends.cudnn.benchmark = False


def build_scheduler(optimizer, warmup_steps: int, total_steps: int):
    """线性 warmup + 余弦退火。

    预热是必须的：编码器加载的是 ImageNet 权重，一上来用大学习率会把
    预训练特征冲掉；随机初始化的分类头也需要几百步才能进入有效区间。
    """

    def lr_lambda(step: int) -> float:
        if step < warmup_steps:
            return (step + 1) / max(1, warmup_steps)
        progress = (step - warmup_steps) / max(1, total_steps - warmup_steps)
        return 0.5 * (1.0 + math.cos(math.pi * min(1.0, progress)))

    return torch.optim.lr_scheduler.LambdaLR(optimizer, lr_lambda)


def to_device(batch, device):
    images, targets = batch
    return images.to(device, non_blocking=True), targets.to(device, non_blocking=True)


# ---------------------------------------------------------------- 评估


@torch.no_grad()
def evaluate_classification(model, loader, device, codes, amp: bool) -> dict:
    """在验证集上算 14 类 AUC、宏平均、重点类与每类最佳阈值。"""
    model.eval()
    scores: list[np.ndarray] = []
    labels: list[np.ndarray] = []

    for batch in loader:
        images, targets = to_device(batch, device)
        with torch.autocast(device_type=device.type, enabled=amp and device.type == "cuda"):
            logits = model(images, task="cls")["cls_logits"]
        scores.append(torch.sigmoid(logits).float().cpu().numpy())
        labels.append(targets.cpu().numpy())

    if not scores:
        return {}

    y_score = np.concatenate(scores)
    y_true = np.concatenate(labels)
    macro, per_class = mt.macro_auc(y_true, y_score, codes)

    thresholds: dict[str, dict] = {}
    for i, code in enumerate(codes):
        best_t, sens, spec = mt.find_best_threshold(y_true[:, i], y_score[:, i])
        thresholds[code] = {
            "threshold": round(best_t, 4),
            "sensitivity": None if np.isnan(sens) else round(sens, 4),
            "specificity": None if np.isnan(spec) else round(spec, 4),
            "auc": None if np.isnan(per_class[code]) else round(per_class[code], 4),
        }

    focus = {
        code: thresholds[code]["auc"]
        for code in dm.FOCUS_LABEL_CODES
        if code in thresholds
    }
    return {
        "auc_macro": None if np.isnan(macro) else round(macro, 4),
        "auc_per_class": {
            k: (None if np.isnan(v) else round(v, 4)) for k, v in per_class.items()
        },
        "auc_focus": focus,
        "sensitivity_focus": {
            code: thresholds[code]["sensitivity"] for code in focus
        },
        "thresholds": thresholds,
        "samples": int(len(y_true)),
    }


@torch.no_grad()
def evaluate_segmentation(model, loader, device, amp: bool, threshold: float = 0.5) -> dict:
    """逐图算 Dice 与 IoU 再平均（与 SIIM-ACR 官方评测口径一致）。"""
    model.eval()
    dices: list[float] = []
    ious: list[float] = []

    for batch in loader:
        images, masks = to_device(batch, device)
        with torch.autocast(device_type=device.type, enabled=amp and device.type == "cuda"):
            logits = model(images, task="seg")["seg_logits"]
        probs = torch.sigmoid(logits.float())
        pred = (probs > threshold).cpu().numpy()
        true = masks.cpu().numpy()
        for i in range(pred.shape[0]):
            dices.append(mt.dice_score(pred[i, 0], true[i, 0]))
            ious.append(mt.iou_score(pred[i, 0], true[i, 0]))

    if not dices:
        return {}
    return {
        "dice": round(float(np.mean(dices)), 4),
        "dice_std": round(float(np.std(dices)), 4),
        "iou": round(float(np.mean(ious)), 4),
        "samples": len(dices),
    }


# ---------------------------------------------------------------- 单轮训练


def train_epoch_joint(
    model,
    loader,
    optimizer,
    scaler,
    scheduler,
    device,
    pos_weight,
    seg_criterion,
    weighting,
    amp: bool,
    grad_clip: float,
    log_every: int = 50,
) -> dict:
    """联合训练一轮。

    loader 由 AlternatingBatchSampler 驱动，保证每个 batch 只来自一个数据集：
    分类样本的 target 是 (B,14)，分割样本是 (B,1,H,W)，混批会在 collate 阶段崩。
    这里按 target 的维度判断该走哪个任务头。
    """
    model.train()
    totals = {"cls": 0.0, "seg": 0.0}
    counts = {"cls": 0, "seg": 0}
    started = time.perf_counter()

    for step, batch in enumerate(loader):
        images, targets = to_device(batch, device)
        task = "cls" if targets.dim() == 2 else "seg"

        optimizer.zero_grad(set_to_none=True)
        with torch.autocast(device_type=device.type, enabled=amp and device.type == "cuda"):
            if task == "cls":
                logits = model(images, task="cls")["cls_logits"]
                raw = F.binary_cross_entropy_with_logits(logits, targets, pos_weight=pos_weight)
                loss = weighting.cls(raw)
            else:
                seg_logits = model(images, task="seg")["seg_logits"]
                raw, _ = seg_criterion(seg_logits, targets)
                loss = weighting.seg(raw)

        scaler.scale(loss).backward()
        if grad_clip > 0:
            # 先 unscale 再裁剪，否则裁的是被 GradScaler 放大过的梯度，等于没裁
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), grad_clip)
        scaler.step(optimizer)
        scaler.update()
        scheduler.step()

        totals[task] += float(loss.detach())
        counts[task] += 1

        if log_every and (step + 1) % log_every == 0:
            elapsed = time.perf_counter() - started
            print(
                f"    step {step + 1:5d} | {task} loss {float(loss.detach()):.4f} "
                f"| {elapsed / (step + 1):.2f}s/step",
                flush=True,
            )

    return {
        "cls_loss": round(totals["cls"] / counts["cls"], 4) if counts["cls"] else None,
        "seg_loss": round(totals["seg"] / counts["seg"], 4) if counts["seg"] else None,
        "cls_steps": counts["cls"],
        "seg_steps": counts["seg"],
        **weighting.state(),
    }


def train_epoch_single(
    model,
    loader,
    optimizer,
    scaler,
    scheduler,
    device,
    task: str,
    pos_weight,
    seg_criterion,
    amp: bool,
    grad_clip: float,
) -> dict:
    """只跑一个任务的一轮，供阶段 1（分割预热）与单任务对照使用。"""
    model.train()
    total = 0.0
    steps = 0

    for batch in loader:
        images, targets = to_device(batch, device)
        optimizer.zero_grad(set_to_none=True)

        with torch.autocast(device_type=device.type, enabled=amp and device.type == "cuda"):
            if task == "cls":
                logits = model(images, task="cls")["cls_logits"]
                loss = F.binary_cross_entropy_with_logits(logits, targets, pos_weight=pos_weight)
            else:
                seg_logits = model(images, task="seg")["seg_logits"]
                loss, _ = seg_criterion(seg_logits, targets)

        scaler.scale(loss).backward()
        if grad_clip > 0:
            scaler.unscale_(optimizer)
            torch.nn.utils.clip_grad_norm_(model.parameters(), grad_clip)
        scaler.step(optimizer)
        scaler.update()
        scheduler.step()

        total += float(loss.detach())
        steps += 1

    return {f"{task}_loss": round(total / steps, 4) if steps else None, f"{task}_steps": steps}


# ---------------------------------------------------------------- 结构自检


def dry_run(config: dict, device: torch.device) -> int:
    """不读数据，只验模型结构、前向形状、反传与显存占用。

    训练机上第一步就该跑这个：数据管线有没有问题、模型能不能拼起来、
    8GB 显存够不够，这三件事在几秒内就能确认，不用等一个 epoch 跑完才发现。
    """
    cls_size = int(config["data"]["cls_size"])
    seg_size = int(config["data"]["seg_size"])
    batch = 2

    model = models.build_model(config).to(device)
    total_params = sum(p.numel() for p in model.parameters())
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    print(f"骨干 {model.encoder_name} | 参数 {total_params / 1e6:.1f}M（可训练 {trainable / 1e6:.1f}M）")

    seg_criterion = ls.DiceBCELoss()
    weighting = ls.UncertaintyWeighting(enabled=True).to(device)

    # ---- 分类通路 ----
    images = torch.randn(batch, 3, cls_size, cls_size, device=device)
    labels = torch.randint(0, 2, (batch, len(dm.LABEL_CODES)), device=device).float()
    logits = model(images, task="cls")["cls_logits"]
    assert logits.shape == (batch, len(dm.LABEL_CODES)), f"分类输出形状错误：{logits.shape}"
    cls_loss = F.binary_cross_entropy_with_logits(logits, labels)
    cls_loss.backward()
    print(f"✓ 分类通路：输入 {tuple(images.shape)} → 输出 {tuple(logits.shape)}，loss {float(cls_loss):.4f}")

    model.zero_grad(set_to_none=True)

    if not model.with_seg:
        print("（未启用分割头，跳过分割通路检查）")
        return 0

    # ---- 分割通路 ----
    images = torch.randn(batch, 3, seg_size, seg_size, device=device)
    masks = (torch.rand(batch, 1, seg_size, seg_size, device=device) > 0.9).float()
    seg_logits = model(images, task="seg")["seg_logits"]
    assert seg_logits.shape == masks.shape, f"分割输出形状错误：{seg_logits.shape} vs {masks.shape}"
    seg_loss, parts = seg_criterion(seg_logits, masks)
    seg_loss.backward()
    print(
        f"✓ 分割通路：输入 {tuple(images.shape)} → 输出 {tuple(seg_logits.shape)}，"
        f"loss {float(seg_loss):.4f}（dice {parts['dice_loss']:.4f} / bce {parts['bce']:.4f}）"
    )

    # ---- 共享性检查：分类的梯度必须能流到编码器 ----
    encoder_grad = sum(
        float(p.grad.abs().sum()) for p in model.encoder.parameters() if p.grad is not None
    )
    print(f"{'✓' if encoder_grad > 0 else '✗'} 编码器梯度总量 {encoder_grad:.4f}（应 > 0，否则共享没生效）")

    if device.type == "cuda":
        allocated = torch.cuda.max_memory_allocated(device) / 1024**3
        print(f"峰值显存 {allocated:.2f} GB（batch={batch}，实际训练按 batch_size 放大估算）")

    print("\n结构自检通过。注意：这只验证了形状与反传，不代表真实数据能训出结果。")
    return 0


# ---------------------------------------------------------------- 主流程


def load_config(path: Path) -> dict:
    import yaml

    return yaml.safe_load(path.read_text(encoding="utf-8"))


def prepare_data(config: dict, workers: int, seed: int):
    """构建四个数据集与对应 DataLoader。

    分割子集从官方 train 里切 10% 做验证：SIIM-ACR 的测试集标注未公开，
    没有真值就算不出 Dice。这个切法是按影像的，同一患者多次检查可能跨集，
    属于已知局限，论文里要写明。
    """
    images_root = (dm.ML_ROOT / config["data"]["chestxray14_root"]).resolve()
    entries = dm.load_entries()
    assignment, _ = dm.load_patient_splits()
    split_map = dm.resolve_image_splits(entries, assignment, dm.load_image_list(dm.TEST_LIST))
    image_paths = ds.scan_image_paths(images_root)

    cls_size = int(config["data"]["cls_size"])
    cls_cache = ds.CACHE_ROOT / "cls"
    datasets: dict[str, object] = {}

    for split, augment in (("train", True), ("val", False)):
        samples, missing = ds.build_classification_samples(entries, split_map, split, image_paths)
        if missing:
            raise SystemExit(
                f"分类 {split} 集有 {len(missing)} 张影像找不到文件，例如 {missing[:3]}；"
                "先跑 dataset.py --check 定位"
            )
        datasets[f"cls_{split}"] = ds.ChestXray14Dataset(
            samples, size=cls_size, cache_dir=cls_cache, augment=augment, seed=seed
        )
        print(f"分类 {split}: {len(samples)} 张")

    if not config["model"].get("with_seg", True):
        return datasets

    seg_root = (dm.ML_ROOT / config["data"]["siim_root"]).resolve()
    rle_csv = (dm.ML_ROOT / config["data"]["siim_rle"]).resolve()
    if not rle_csv.exists():
        print(f"⚠️ 找不到分割清单 {rle_csv}，本次只训分类分支")
        config["model"]["with_seg"] = False
        return datasets

    seg_cache = ds.CACHE_ROOT / "seg"
    seg_samples, missing = ds.build_segmentation_samples(seg_root, rle_csv)
    if missing:
        raise SystemExit(f"分割集缺 {len(missing)} 张影像，例如 {missing[:3]}")

    rng = np.random.default_rng(seed)
    order = rng.permutation(len(seg_samples))
    val_count = max(1, int(len(seg_samples) * 0.1))
    val_idx = set(order[:val_count].tolist())

    train_samples = [s for i, s in enumerate(seg_samples) if i not in val_idx]
    val_samples = [s for i, s in enumerate(seg_samples) if i in val_idx]
    rle_map = ds.load_seg_rle(rle_csv)
    seg_size = int(config["data"]["seg_size"])

    datasets["seg_train"] = ds.SiimAcrDataset(
        train_samples, size=seg_size, cache_dir=seg_cache, rle_map=rle_map, augment=True, seed=seed
    )
    datasets["seg_val"] = ds.SiimAcrDataset(
        val_samples, size=seg_size, cache_dir=seg_cache, rle_map=rle_map, augment=False, seed=seed
    )
    print(f"分割 train: {len(train_samples)} 张 / val: {len(val_samples)} 张")
    return datasets


def make_loaders(datasets: dict, config: dict, workers: int, seed: int):
    batch_size = int(config["train"]["batch_size"])
    common = {"num_workers": workers, "pin_memory": torch.cuda.is_available()}
    if workers > 0:
        common["persistent_workers"] = True

    loaders = {}
    if "cls_train" in datasets:
        loaders["cls_train"] = DataLoader(
            datasets["cls_train"], batch_size=batch_size, shuffle=True, drop_last=True, **common
        )
    for key in ("cls_val", "seg_val", "seg_train"):
        if key in datasets:
            loaders[key] = DataLoader(
                datasets[key], batch_size=batch_size, shuffle=False, **common
            )
    return loaders


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="胸片多任务模型训练")
    parser.add_argument("--config", type=Path, default=dm.ML_ROOT / "configs" / "default.yaml")
    parser.add_argument("--exp-name", type=str, default=None)
    parser.add_argument("--encoder", type=str, default=None, help="resnet50 / densenet121")
    parser.add_argument("--no-seg", action="store_true", help="只训分类（对照实验）")
    parser.add_argument("--dry-run", action="store_true", help="只做结构自检，不读数据")
    parser.add_argument("--resume", type=Path, default=None, help="从 last.pt 续训")
    parser.add_argument("--workers", type=int, default=None)
    parser.add_argument("--epochs", type=int, default=None, help="覆盖总轮数，用于快速试跑")
    parser.add_argument("--batch-size", type=int, default=None)
    args = parser.parse_args(argv)

    config = load_config(args.config)
    if args.encoder:
        config["model"]["encoder"] = args.encoder
    if args.no_seg:
        config["model"]["with_seg"] = False
    if args.batch_size:
        config["train"]["batch_size"] = args.batch_size

    exp_name = args.exp_name or config["experiment"]["name"]
    if config["model"].get("with_seg", True):
        exp_name = f"{exp_name}_{config['model']['encoder']}_mtl"
    else:
        exp_name = f"{exp_name}_{config['model']['encoder']}_cls"

    seed = int(config["experiment"]["seed"])
    set_seed(seed)

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"设备 {device}" + (f"（{torch.cuda.get_device_name(0)}）" if device.type == "cuda" else ""))

    if args.dry_run:
        return dry_run(config, device)

    out_dir = Path(config["experiment"]["output_dir"]) / exp_name
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "config.yaml").write_text(
        json.dumps(config, ensure_ascii=False, indent=1), encoding="utf-8"
    )

    workers = args.workers if args.workers is not None else int(config["data"]["num_workers"])
    datasets = prepare_data(config, workers, seed)
    loaders = make_loaders(datasets, config, workers, seed)

    model = models.build_model(config).to(device)
    weighting = ls.UncertaintyWeighting(
        init_log_sigma=float(config["loss"]["multi_task"]["init_log_sigma"]),
        enabled=config["model"].get("with_seg", True),
    ).to(device)

    # 分类的 pos_weight 按训练集真实分布算，方案第八节（一）的「逐类加权交叉熵」
    train_matrix = ds.build_label_matrix(datasets["cls_train"].samples)
    pos_weight_np, weight_warnings = ls.compute_pos_weight(train_matrix, dm.LABEL_CODES)
    pos_weight = torch.tensor(pos_weight_np, dtype=torch.float32, device=device)
    for warning in weight_warnings:
        print(f"⚠️ {warning}")
    print("pos_weight: " + ", ".join(f"{c}={w:.1f}" for c, w in zip(dm.LABEL_CODES, pos_weight_np)))

    train_cfg = config["train"]
    base_lr = float(train_cfg["lr"])
    optimizer = torch.optim.AdamW(
        models.parameter_groups(model, encoder_lr=base_lr * 0.1, head_lr=base_lr)
        + [{"params": [weighting.log_sigma_cls, weighting.log_sigma_seg], "lr": base_lr}],
        lr=base_lr,
        weight_decay=float(train_cfg["weight_decay"]),
    )

    epochs_stage1 = int(train_cfg["epochs_stage1"]) if config["model"].get("with_seg") else 0
    epochs_joint = int(train_cfg["epochs_joint"])
    if args.epochs:
        epochs_stage1 = min(epochs_stage1, max(1, args.epochs // 4))
        epochs_joint = args.epochs

    # 阶段 2 的训练流必须先建出来再算总步数：交替采样器的批次总数取决于
    # 两个数据集的样本量与采样比例，不等于分类 loader 的长度。总步数算错
    # 会让余弦退火在半路就降到 0（或到最后都没降下来），影响收敛质量。
    sampler = None
    train_loader = loaders["cls_train"]
    if config["model"].get("with_seg") and "seg_train" in datasets:
        combined = ConcatDataset([datasets["cls_train"], datasets["seg_train"]])
        sampler = ds.AlternatingBatchSampler(
            cls_count=len(datasets["cls_train"]),
            seg_count=len(datasets["seg_train"]),
            batch_size=int(train_cfg["batch_size"]),
            ratio=tuple(train_cfg["sampling_ratio"]),
            seed=seed,
        )
        train_loader = DataLoader(
            combined,
            batch_sampler=sampler,
            num_workers=workers,
            pin_memory=torch.cuda.is_available(),
        )

    steps_stage1 = len(loaders["seg_train"]) * epochs_stage1 if "seg_train" in loaders else 0
    steps_joint = len(train_loader) * epochs_joint
    total_steps = max(1, steps_stage1 + steps_joint)
    scheduler = build_scheduler(
        optimizer, int(float(train_cfg["warmup_epochs"]) * len(train_loader)), total_steps
    )

    amp = bool(train_cfg.get("amp", True)) and device.type == "cuda"
    scaler = torch.amp.GradScaler("cuda", enabled=amp)
    seg_criterion = ls.DiceBCELoss(
        dice_weight=float(config["loss"]["seg"]["dice_weight"]),
        bce_weight=float(config["loss"]["seg"]["bce_weight"]),
    )
    grad_clip = float(train_cfg.get("grad_clip", 1.0))

    start_epoch = 0
    best_score = -math.inf
    history: list[dict] = []
    started_at = time.strftime("%Y-%m-%dT%H:%M:%S")

    if args.resume:
        ckpt = torch.load(args.resume, map_location=device, weights_only=False)
        model.load_state_dict(ckpt["model"])
        optimizer.load_state_dict(ckpt["optimizer"])
        scheduler.load_state_dict(ckpt["scheduler"])
        start_epoch = int(ckpt["epoch"]) + 1
        best_score = float(ckpt.get("best_score", -math.inf))
        history = ckpt.get("history", [])
        print(f"从 {args.resume} 续训，从第 {start_epoch + 1} 轮开始")

    def evaluate_all() -> dict:
        result: dict = {}
        if "cls_val" in loaders:
            result.update(evaluate_classification(model, loaders["cls_val"], device, dm.LABEL_CODES, amp))
        if "seg_val" in loaders:
            result["seg"] = evaluate_segmentation(model, loaders["seg_val"], device, amp)
        return result

    def save_checkpoint(epoch: int, score: float, name: str) -> None:
        torch.save(
            {
                "model": model.state_dict(),
                "optimizer": optimizer.state_dict(),
                "scheduler": scheduler.state_dict(),
                "epoch": epoch,
                "best_score": score,
                "history": history,
                "config": config,
                "encoder": model.encoder_name,
                "with_seg": model.with_seg,
                "label_codes": list(dm.LABEL_CODES),
                # 导出脚本要拿这个时间戳去登记模型版本，缺了会让后端记录训练时间为空
                "trained_at": started_at,
                "seed": seed,
            },
            out_dir / name,
        )

    log_path = out_dir / "train.jsonl"

    def log(record: dict) -> None:
        history.append(record)
        with log_path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
        print(json.dumps(record, ensure_ascii=False))

    # ---- 阶段 1：分割分支预热 ----
    if epochs_stage1 and "seg_train" in loaders:
        print(f"\n=== 阶段 1：分割分支预热 {epochs_stage1} 轮 ===")
        for epoch in range(start_epoch, epochs_stage1):
            stats = train_epoch_single(
                model, loaders["seg_train"], optimizer, scaler, scheduler, device,
                "seg", pos_weight, seg_criterion, amp, grad_clip,
            )
            eval_result = evaluate_all()
            record = {"stage": "seg_warmup", "epoch": epoch + 1, **stats, **eval_result}
            log(record)

    # ---- 阶段 2：交替联合训练 ----
    print(f"\n=== 阶段 2：{'交替联合' if sampler else '单分类'}训练 {epochs_joint} 轮 ===")
    for epoch in range(max(epochs_stage1, start_epoch), epochs_stage1 + epochs_joint):
        if sampler is not None:
            sampler.set_epoch(epoch)
        if sampler is not None and "seg_train" in datasets:
            stats = train_epoch_joint(
                model, train_loader, optimizer, scaler, scheduler, device,
                pos_weight, seg_criterion, weighting, amp, grad_clip,
            )
        else:
            stats = train_epoch_single(
                model, train_loader, optimizer, scaler, scheduler, device,
                "cls", pos_weight, seg_criterion, amp, grad_clip,
            )

        eval_result = evaluate_all()
        # 选优口径：有分类指标就按宏平均 AUC，纯分割实验退回 Dice
        score = eval_result.get("auc_macro") or eval_result.get("seg", {}).get("dice") or -math.inf
        record = {"stage": "joint", "epoch": epoch + 1, **stats, **eval_result, "score": score}
        log(record)

        save_checkpoint(epoch, best_score, "last.pt")
        if score > best_score:
            best_score = score
            save_checkpoint(epoch, best_score, "best.pt")
            print(f"  ↑ 新的最佳（score={score}），已保存 best.pt")

    # ---- 汇总指标，供导出与后端导入 ----
    best_ckpt_path = out_dir / "best.pt"
    if best_ckpt_path.exists():
        ckpt = torch.load(best_ckpt_path, map_location=device, weights_only=False)
        model.load_state_dict(ckpt["model"])
    final = evaluate_all()

    metrics_path = out_dir / "metrics.json"
    metrics_path.write_text(
        json.dumps(
            {
                "experiment": exp_name,
                "encoder": model.encoder_name,
                "with_seg": model.with_seg,
                "seed": seed,
                "best_score": best_score,
                "eval": final,
                "pos_weight": {c: round(float(w), 3) for c, w in zip(dm.LABEL_CODES, pos_weight_np)},
                "train_data_desc": f"ChestX-ray14 train {len(datasets['cls_train'])} 张"
                + (f" + SIIM-ACR {len(datasets['seg_train'])} 张" if "seg_train" in datasets else ""),
            },
            ensure_ascii=False,
            indent=1,
        ),
        encoding="utf-8",
    )
    print(f"\n训练完成，指标写入 {metrics_path}")
    print("下一步：python ml/scripts/export_onnx.py --checkpoint " + str(best_ckpt_path))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
