"""共享编码器 + 双任务头的模型定义。

对应方案说明第五、九节：
- 编码器提取多尺度特征，分类头输出 14 类多标签概率，分割头通过跳跃连接
  恢复空间分辨率并输出病灶掩膜；
- 两个任务头共享同一份编码结果，这是本设计与「两个独立模型」的根本区别。

骨干默认 ResNet50（方案第九节的选型），可切 densenet121 做对照实验。
两者都按 (c1, c2, c3, c4) 四档分辨率暴露特征，解码器只依赖这个接口，
换骨干不需要改解码器。

⚠️ 本模块依赖 torch，只能在训练机上跑。本机（无 GPU、装不了 torch）
   只做语法与结构审查，实际前向正确性需要在 GPU 机器上验证。
"""

from __future__ import annotations

try:
    import torch
    import torch.nn as nn
    import torch.nn.functional as F
except ImportError as exc:  # pragma: no cover
    raise ImportError(
        "models.py 需要 torch。请在训练机上执行 "
        "pip install -r ml/requirements.txt，或先跑 ml/scripts/dataset.py --check 验证数据侧。"
    ) from exc


# ---------------------------------------------------------------- 编码器


class ResNetEncoder(nn.Module):
    """ResNet50 四档特征。

    输出通道 (256, 512, 1024, 2048)，对应 /4、/8、/16、/32 分辨率。
    拆开写而不是直接用 resnet.children()，是因为要同时拿到中间层给解码器
    做跳跃连接，也要拿到最深特征给分类头。
    """

    def __init__(self, pretrained: bool = True) -> None:
        super().__init__()
        from torchvision.models import ResNet50_Weights, resnet50

        weights = ResNet50_Weights.IMAGENET1K_V1 if pretrained else None
        model = resnet50(weights=weights)

        self.stem = nn.Sequential(model.conv1, model.bn1, model.relu, model.maxpool)
        self.layer1 = model.layer1
        self.layer2 = model.layer2
        self.layer3 = model.layer3
        self.layer4 = model.layer4
        self.out_channels = (256, 512, 1024, 2048)

    def forward(self, x: torch.Tensor):
        x = self.stem(x)
        c1 = self.layer1(x)      # /4
        c2 = self.layer2(c1)     # /8
        c3 = self.layer3(c2)     # /16
        c4 = self.layer4(c3)     # /32
        return c1, c2, c3, c4


class DenseNetEncoder(nn.Module):
    """DenseNet121 四档特征，作为 ResNet50 的对照骨干。

    输出通道 (256, 512, 1024, 1024)。注意 denseblock4 后仍有 norm5 + relu，
    漏掉这一步会让分类头吃到的特征分布偏掉，指标莫名低一截。
    """

    def __init__(self, pretrained: bool = True) -> None:
        super().__init__()
        from torchvision.models import DenseNet121_Weights, densenet121

        weights = DenseNet121_Weights.IMAGENET1K_V1 if pretrained else None
        model = densenet121(weights=weights)
        features = model.features

        self.stem = nn.Sequential(
            features.conv0, features.norm0, features.relu0, features.pool0
        )  # /4
        self.block1 = features.denseblock1
        self.trans1 = features.transition1
        self.block2 = features.denseblock2
        self.trans2 = features.transition2
        self.block3 = features.denseblock3
        self.trans3 = features.transition3
        self.block4 = features.denseblock4
        self.norm5 = features.norm5
        self.out_channels = (256, 512, 1024, 1024)

    def forward(self, x: torch.Tensor):
        x = self.stem(x)
        c1 = self.block1(x)            # /4
        x = self.trans1(c1)
        c2 = self.block2(x)            # /8
        x = self.trans2(c2)
        c3 = self.block3(x)            # /16
        x = self.trans3(c3)
        c4 = F.relu(self.norm5(self.block4(x)), inplace=True)  # /32
        return c1, c2, c3, c4


def build_encoder(name: str = "resnet50", pretrained: bool = True) -> nn.Module:
    name = name.lower()
    if name == "resnet50":
        return ResNetEncoder(pretrained)
    if name == "densenet121":
        return DenseNetEncoder(pretrained)
    raise ValueError(f"不支持的骨干：{name}（可选 resnet50 / densenet121）")


# ---------------------------------------------------------------- 解码器


class ConvBlock(nn.Module):
    """解码器的基础卷积块：3×3 卷积 ×2 + BatchNorm + ReLU。"""

    def __init__(self, in_channels: int, out_channels: int) -> None:
        super().__init__()
        self.block = nn.Sequential(
            nn.Conv2d(in_channels, out_channels, 3, padding=1, bias=False),
            nn.BatchNorm2d(out_channels),
            nn.ReLU(inplace=True),
            nn.Conv2d(out_channels, out_channels, 3, padding=1, bias=False),
            nn.BatchNorm2d(out_channels),
            nn.ReLU(inplace=True),
        )

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        return self.block(x)


class UNetDecoder(nn.Module):
    """U-Net 解码器：逐级上采样并与编码器的同尺度特征拼接。

    用 interpolate + 卷积做上采样而不是 ConvTranspose2d：转置卷积在医学影像
    分割里容易产生棋盘格伪影，而这些伪影会被误当成病灶边缘，Dice 上不一定
    看得出来，但后处理（连通域、边缘平滑）会很麻烦。
    """

    def __init__(
        self,
        encoder_channels: tuple[int, int, int, int],
        seg_classes: int = 1,
        decoder_channels: tuple[int, int, int] = (256, 128, 64),
    ) -> None:
        super().__init__()
        c1, c2, c3, c4 = encoder_channels
        d1, d2, d3 = decoder_channels

        # /32 → /16，与 c3 拼接
        self.up4 = ConvBlock(c4 + c3, d1)
        # /16 → /8，与 c2 拼接
        self.up3 = ConvBlock(d1 + c2, d2)
        # /8 → /4，与 c1 拼接
        self.up2 = ConvBlock(d2 + c1, d3)
        # /4 → /1，不再拼接，只用编码器入口前的细节靠卷积补
        self.up1 = ConvBlock(d3, d3)
        self.head = nn.Conv2d(d3, seg_classes, kernel_size=1)

    @staticmethod
    def _upsample(x: torch.Tensor, target: torch.Tensor) -> torch.Tensor:
        """上采样到 target 的空间尺寸，保证拼接时尺寸完全对齐。

        直接写 scale_factor=2 在输入尺寸不是 32 的整数倍时会差一个像素，
        cat 就会报维度不匹配，所以按目标尺寸插值更稳。
        """
        return F.interpolate(x, size=target.shape[-2:], mode="bilinear", align_corners=False)

    def forward(self, c1, c2, c3, c4) -> torch.Tensor:
        x = self.up4(torch.cat([self._upsample(c4, c3), c3], dim=1))
        x = self.up3(torch.cat([self._upsample(x, c2), c2], dim=1))
        x = self.up2(torch.cat([self._upsample(x, c1), c1], dim=1))

        # 最后一级从 /4 直接放大 4 倍到输入分辨率。用尺寸而不是 scale_factor，
        # 避免输入不是 32 整数倍时差一个像素、后面和标签对不上。
        target = (c1.shape[-2] * 4, c1.shape[-1] * 4)
        x = F.interpolate(x, size=target, mode="bilinear", align_corners=False)
        return self.head(self.up1(x))


# ---------------------------------------------------------------- 完整模型


class MultiTaskNet(nn.Module):
    """共享编码器 + 分类头 + 分割头。

    forward 用 task 参数控制走哪条路，原因是两个通路的输入分辨率不同
    （分类 224、分割 512），同一个 batch 里不可能混着跑：一个 batch 要么
    全是分类样本，要么全是分割样本。这与 dataset.py 里按整批交替采样的
    设计是配套的。

    task="both" 只在输入分辨率一致时才有意义（例如推理时统一用 512），
    训练阶段不会用到。
    """

    def __init__(
        self,
        encoder_name: str = "resnet50",
        num_classes: int = 14,
        seg_classes: int = 1,
        pretrained: bool = True,
        dropout: float = 0.3,
        with_seg: bool = True,
    ) -> None:
        super().__init__()
        self.encoder = build_encoder(encoder_name, pretrained)
        self.encoder_name = encoder_name
        self.num_classes = num_classes
        self.with_seg = with_seg

        c4_channels = self.encoder.out_channels[3]

        # 分类头：全局池化后接一层线性映射。多标签任务不加 softmax，
        # 每一类独立做 sigmoid，24% 的影像有多于一个标签。
        self.dropout = nn.Dropout(dropout)
        self.classifier = nn.Linear(c4_channels, num_classes)

        if with_seg:
            self.decoder = UNetDecoder(self.encoder.out_channels, seg_classes)
        else:
            self.decoder = None

        self._init_heads()

    def _init_heads(self) -> None:
        """分类头用小方差初始化。

        预训练骨干的深层特征方差较大，直接用默认初始化会让初始 logits 偏大，
        sigmoid 一上来就饱和到 0 或 1，BCE 的梯度接近 0，前几个 epoch 白跑。
        """
        nn.init.normal_(self.classifier.weight, std=0.01)
        nn.init.zeros_(self.classifier.bias)

    def forward(self, x: torch.Tensor, task: str = "cls") -> dict[str, torch.Tensor]:
        if task == "seg" and self.decoder is None:
            raise RuntimeError("当前模型未启用分割头（with_seg=False）")

        c1, c2, c3, c4 = self.encoder(x)
        outputs: dict[str, torch.Tensor] = {}

        if task in ("cls", "both"):
            pooled = F.adaptive_avg_pool2d(c4, 1).flatten(1)
            outputs["cls_logits"] = self.classifier(self.dropout(pooled))

        if task in ("seg", "both"):
            outputs["seg_logits"] = self.decoder(c1, c2, c3, c4)

        return outputs


def build_model(config: dict) -> MultiTaskNet:
    """按 default.yaml 的 model 段构建模型。"""
    model_cfg = config.get("model", {})
    return MultiTaskNet(
        encoder_name=model_cfg.get("encoder", "resnet50"),
        num_classes=int(model_cfg.get("num_classes", 14)),
        seg_classes=int(model_cfg.get("seg_classes", 1)),
        pretrained=bool(model_cfg.get("encoder_pretrained", True)),
        dropout=float(model_cfg.get("dropout", 0.3)),
        with_seg=bool(model_cfg.get("with_seg", True)),
    )


def parameter_groups(model: nn.Module, encoder_lr: float, head_lr: float) -> list[dict]:
    """编码器与任务头用不同学习率。

    预训练编码器已经收敛，用大学习率会把预训练特征打散；而随机初始化的
    分类头/解码器需要更大的步长才能快速进入有效区间。这是微调的标准做法。
    """
    encoder_params, head_params = [], []
    for name, param in model.named_parameters():
        if not param.requires_grad:
            continue
        (encoder_params if name.startswith("encoder.") else head_params).append(param)

    return [
        {"params": encoder_params, "lr": encoder_lr},
        {"params": head_params, "lr": head_lr},
    ]
