"""把训练好的权重导出成 ONNX，交给后端服务层推理。

对应方案说明第五、九节：算法层在训练阶段用 PyTorch，训练完成后导出为 ONNX
交由服务层调用，使训练环境与部署环境解耦——服务端不需要安装完整的深度学习
框架，部署体积与启动时间都显著降低。

为什么导出两个文件而不是一个：
分类通路输入 224、分割通路输入 512。同一个 ONNX 图只有一个输入尺寸，
塞进两个头会让 224 输入下的分割输出退化成 7×7 再上采样，结果没有意义。
因此分类与分割各导一个，用 manifest.json 把它们绑在同一个模型版本上。

用法（训练机上）：
    python ml/scripts/export_onnx.py --checkpoint runs/xxx/best.pt
    python ml/scripts/export_onnx.py --checkpoint runs/xxx/best.pt --verify

产出：
    <checkpoint 同目录>/onnx/cls.onnx
    <checkpoint 同目录>/onnx/seg.onnx         （训练时启用了分割头才有）
    <checkpoint 同目录>/onnx/manifest.json    后端导入时按这个文件登记版本

⚠️ 本机没有 torch，这个脚本只做过语法检查，实际导出必须在训练机上跑。
"""

from __future__ import annotations

import argparse
import json
import sys
import urllib.error
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import dataset as ds  # noqa: E402
import dataset_meta as dm  # noqa: E402

if not ds.HAS_TORCH:
    raise SystemExit("未安装 torch，无法导出 ONNX。请在训练机上运行本脚本。")

import torch  # noqa: E402

import models  # noqa: E402

OPSET = 17


class _TaskWrapper(torch.nn.Module):
    """把 MultiTaskNet 的 dict 输出摊平成一个张量。

    ONNX 导出对 dict 输出的支持依赖 torch 版本，包一层返回单张量最稳，
    推理侧也不用再解析嵌套结构。
    """

    def __init__(self, model: models.MultiTaskNet, task: str) -> None:
        super().__init__()
        self.model = model
        self.task = task

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        out = self.model(x, task=self.task)
        return out["cls_logits"] if self.task == "cls" else out["seg_logits"]


def export_one(model, task: str, size: int, path: Path) -> int:
    """导出单个通路，返回文件字节数。"""
    wrapper = _TaskWrapper(model, task).eval()
    dummy = torch.randn(1, 3, size, size)

    path.parent.mkdir(parents=True, exist_ok=True)
    torch.onnx.export(
        wrapper,
        dummy,
        str(path),
        input_names=["input"],
        output_names=["logits"],
        # 只开 batch 维动态：推理时可能一次送多张。空间维固定，
        # 因为预处理已经把影像统一到 size，动态空间维会让某些算子退化。
        dynamic_axes={"input": {0: "batch"}, "logits": {0: "batch"}},
        opset_version=OPSET,
        do_constant_folding=True,
    )
    return path.stat().st_size


def verify_onnx(path: Path, task: str, size: int, model, atol: float = 1e-4) -> bool:
    """用 onnxruntime 跑一遍并与 PyTorch 输出比对。

    导出成功不等于导出正确：算子融合、精度转换都可能让输出悄悄偏移。
    数值比对是唯一能抓住这类问题的手段，不要因为「导出没报错」就认为通过。
    """
    try:
        import numpy as np
        import onnxruntime as ort
    except ImportError:
        print("  ⚠️ 未安装 onnxruntime，跳过数值校验（部署前务必补做）")
        return False

    wrapper = _TaskWrapper(model, task).eval()
    dummy_np = np.random.randn(2, 3, size, size).astype(np.float32)

    with torch.no_grad():
        reference = wrapper(torch.from_numpy(dummy_np)).numpy()

    session = ort.InferenceSession(str(path), providers=["CPUExecutionProvider"])
    actual = session.run(None, {"input": dummy_np})[0]

    if reference.shape != actual.shape:
        print(f"  ✗ 形状不一致：torch {reference.shape} vs onnx {actual.shape}")
        return False

    max_diff = float(np.abs(reference - actual).max())
    ok = max_diff <= atol
    print(f"  {'✓' if ok else '✗'} 数值比对 最大绝对误差 {max_diff:.2e}（阈值 {atol:.0e}）")
    return ok


def register_version(manifest_path: Path, base_url: str, token: str, model_file: str) -> bool:
    """调后端接口登记模型版本。

    对应 README 里标为「未实现」的三个接口中的导入接口。请求体契约如下，
    后端实现时按这个对齐：

        POST /api/v1/model-versions
        {
          "name":       模型名（实验名）
          "version":    版本号（用训练时间戳，天然单调）
          "file_path":  相对 backend/storage 的模型路径
          "framework":  "onnx"
          "input_size": 224
          "metrics":    {"auc_macro": 0.83, "auc_per_class": {...}, "dice": 0.71}
          "trained_at": ISO 时间
          "train_data_desc": "ChestX-ray14 train 74050 张 + SIIM-ACR xxx 张"
          "label_codes": ["Atelectasis", ...]
        }

    返回的版本默认是停用状态，需要在系统管理页手动启用（或调启用接口），
    这是刻意的：新权重直接上线风险太大，必须人工确认一次。
    """
    payload = json.loads(manifest_path.read_text(encoding="utf-8"))
    body = json.dumps(
        {
            "name": payload["name"],
            "version": payload["version"],
            "file_path": model_file,
            "framework": "onnx",
            "input_size": payload["inputs"]["cls"]["size"],
            "metrics": payload["metrics"],
            "trained_at": payload["trained_at"],
            "train_data_desc": payload["train_data_desc"],
            "label_codes": payload["label_codes"],
        },
        ensure_ascii=False,
    ).encode("utf-8")

    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/api/v1/model-versions",
        data=body,
        method="POST",
        headers={"Content-Type": "application/json", "Authorization": f"Bearer {token}"},
    )
    try:
        with urllib.request.urlopen(request, timeout=15) as response:
            print(f"  ✓ 已登记模型版本，HTTP {response.status}")
            return True
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:300]
        print(f"  ✗ 登记失败 HTTP {exc.code}：{detail}")
        if exc.code == 404:
            print("    该接口目前尚未实现，先手动在系统管理页导入，或等接口补齐")
        return False
    except urllib.error.URLError as exc:
        print(f"  ✗ 连不上后端：{exc.reason}")
        return False


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="导出 ONNX 并生成模型版本清单")
    parser.add_argument("--checkpoint", type=Path, required=True, help="best.pt 路径")
    parser.add_argument("--out", type=Path, default=None, help="输出目录，默认与 checkpoint 同级 onnx/")
    parser.add_argument("--verify", action="store_true", help="用 onnxruntime 做数值比对")
    parser.add_argument("--register", action="store_true", help="导出后调用后端接口登记版本")
    parser.add_argument("--base-url", type=str, default="http://127.0.0.1:8000")
    parser.add_argument("--token", type=str, default="", help="管理员 JWT")
    args = parser.parse_args(argv)

    if not args.checkpoint.exists():
        print(f"✗ 找不到权重文件：{args.checkpoint}")
        return 1

    device = torch.device("cpu")  # 导出统一在 CPU 上做，避免不同显卡带来的图差异
    checkpoint = torch.load(args.checkpoint, map_location=device, weights_only=False)
    config = checkpoint["config"]

    model = models.build_model(config).to(device)
    model.load_state_dict(checkpoint["model"])
    model.eval()

    cls_size = int(config["data"]["cls_size"])
    seg_size = int(config["data"]["seg_size"])
    out_dir = args.out or args.checkpoint.parent / "onnx"
    out_dir.mkdir(parents=True, exist_ok=True)

    print(f"骨干 {checkpoint.get('encoder')} | 分割头 {'启用' if model.with_seg else '未启用'}")

    sizes: dict[str, dict] = {}
    all_ok = True

    cls_path = out_dir / "cls.onnx"
    bytes_cls = export_one(model, "cls", cls_size, cls_path)
    print(f"✓ 分类通路 → {cls_path.name}（{bytes_cls / 1e6:.1f} MB，输入 {cls_size}）")
    sizes["cls"] = {"file": cls_path.name, "size": cls_size, "bytes": bytes_cls}
    if args.verify:
        all_ok &= verify_onnx(cls_path, "cls", cls_size, model)

    if model.with_seg:
        seg_path = out_dir / "seg.onnx"
        bytes_seg = export_one(model, "seg", seg_size, seg_path)
        print(f"✓ 分割通路 → {seg_path.name}（{bytes_seg / 1e6:.1f} MB，输入 {seg_size}）")
        sizes["seg"] = {"file": seg_path.name, "size": seg_size, "bytes": bytes_seg}
        if args.verify:
            all_ok &= verify_onnx(seg_path, "seg", seg_size, model)

    # 指标与标签顺序一并落进清单：推理侧的输出是 14 维向量，
    # 没有 label_codes 就无法解释每一维是什么，这是最容易出错的地方
    metrics_path = args.checkpoint.parent / "metrics.json"
    metrics_payload: dict = {}
    if metrics_path.exists():
        metrics_payload = json.loads(metrics_path.read_text(encoding="utf-8"))

    manifest = {
        "name": args.checkpoint.parent.name,
        "version": args.checkpoint.parent.name,
        "framework": "onnx",
        "opset": OPSET,
        "encoder": checkpoint.get("encoder"),
        "with_seg": model.with_seg,
        "inputs": sizes,
        "label_codes": list(checkpoint.get("label_codes", dm.LABEL_CODES)),
        "metrics": metrics_payload.get("eval", {}),
        "trained_at": checkpoint.get("trained_at", ""),
        "train_data_desc": metrics_payload.get("train_data_desc", ""),
        "note": "推理时 cls.onnx 用 224 输入、seg.onnx 用 512 输入；输出 logits 需自行 sigmoid",
    }
    manifest_path = out_dir / "manifest.json"
    manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"✓ 清单 → {manifest_path}")

    if args.verify and not all_ok:
        print("\n✗ 数值校验未通过，不要把这个权重放进系统")
        return 1

    if args.register:
        if not args.token:
            print("\n✗ 登记需要管理员 JWT，请通过 --token 传入（登录接口返回的 access_token）")
            return 1
        print("\n登记模型版本：")
        if not register_version(manifest_path, args.base_url, args.token, str(cls_path)):
            return 1

    print("\n下一步：在系统管理页「模型版本」里启用该版本，并按类别核对阈值。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
