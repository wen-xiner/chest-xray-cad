"""影像解析服务。

系统要同时吃两类数据：
- 院内上传：真 DICOM，带患者标识、检查号、窗宽窗位、像素间距
- 公开数据集：ChestX-ray14 是预处理后的 PNG，只有像素，没有上述任何标签

两者的读取方式、可用元数据都不同，因此统一收敛为一个 ProbeResult，
下游（入库、缩略图、预览）只认这个结构，不再关心原始格式。

窗宽窗位说明：这里不做 RescaleSlope/Intercept 的线性变换，
胸片 CR/DX 的该值通常为 1/0，做了反而可能引入与前端渲染不一致的偏差；
若将来接入 CT 之类需要标定值的模态，应在此处补 rescale 再映射。
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path

import numpy as np
import pydicom
from PIL import Image

DICOM_SUFFIXES = {".dcm", ".dicom", ".ima"}
RASTER_SUFFIXES = {".png", ".jpg", ".jpeg", ".bmp", ".tif", ".tiff"}


class ImageSourceError(Exception):
    """影像读取失败的基类。"""


class UnsupportedFormatError(ImageSourceError):
    """后缀不属于可识别的影像格式。"""


class CorruptImageError(ImageSourceError):
    """文件损坏或缺少必要的像素数据。"""


@dataclass
class ProbeResult:
    """统一的影像探测结果。DICOM 独有字段对 PNG 一律为 None，不臆造值。"""

    file_format: str
    width: int | None = None
    height: int | None = None
    bits_allocated: int | None = None
    photometric: str | None = None
    window_center: float | None = None
    window_width: float | None = None
    pixel_spacing: float | None = None

    # ---- 患者 ----
    patient_id: str | None = None
    patient_name: str | None = None
    patient_gender: str | None = None
    patient_birth_date: date | None = None

    # ---- 检查 ----
    study_instance_uid: str | None = None
    accession_no: str | None = None
    study_datetime: datetime | None = None
    modality: str | None = None
    body_part: str | None = None
    view_position: str | None = None

    # ---- 设备与机构 ----
    device_name: str | None = None
    device_serial: str | None = None
    institution: str | None = None

    warnings: list[str] = field(default_factory=list)


def _first(value):
    """DICOM 里 WindowCenter 等可能是多值，统一取第一个。"""
    if value is None:
        return None
    if isinstance(value, (list, tuple)) or value.__class__.__name__ == "MultiValue":
        return value[0] if len(value) else None
    return value


def _to_float(value) -> float | None:
    value = _first(value)
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _to_text(value) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    # DICOM PersonName 用 ^ 分隔姓与名，转成空格便于展示
    text = text.replace("^", " ").strip()
    return text or None


def _parse_dicom_date(value) -> date | None:
    text = _to_text(value)
    if not text or len(text) < 8:
        return None
    try:
        return date(int(text[0:4]), int(text[4:6]), int(text[6:8]))
    except ValueError:
        return None


def _parse_dicom_time(value) -> tuple[int, int, int] | None:
    text = _to_text(value)
    if not text or len(text) < 2:
        return None
    digits = "".join(ch for ch in text if ch.isdigit())
    if len(digits) < 2:
        return None
    try:
        hour = int(digits[0:2])
        minute = int(digits[2:4]) if len(digits) >= 4 else 0
        second = int(digits[4:6]) if len(digits) >= 6 else 0
        return hour, minute, second
    except ValueError:
        return None


def _probe_dicom(path: Path) -> ProbeResult:
    try:
        ds = pydicom.dcmread(str(path), force=False, stop_before_pixels=False)
    except Exception as exc:  # noqa: BLE001 pydicom 抛出的异常类型较杂
        raise CorruptImageError(f"DICOM 解析失败：{exc}") from exc

    result = ProbeResult(file_format="dicom")
    result.width = int(ds.get("Columns") or 0) or None
    result.height = int(ds.get("Rows") or 0) or None
    result.bits_allocated = int(ds.get("BitsAllocated") or 0) or None
    result.photometric = _to_text(ds.get("PhotometricInterpretation"))
    result.window_center = _to_float(ds.get("WindowCenter"))
    result.window_width = _to_float(ds.get("WindowWidth"))

    spacing = ds.get("PixelSpacing")
    if spacing is not None:
        values = list(spacing) if hasattr(spacing, "__iter__") else [spacing]
        if values:
            result.pixel_spacing = _to_float(values[0])

    result.patient_id = _to_text(ds.get("PatientID"))
    result.patient_name = _to_text(ds.get("PatientName"))
    result.patient_gender = _to_text(ds.get("PatientSex"))
    result.patient_birth_date = _parse_dicom_date(ds.get("PatientBirthDate"))

    result.study_instance_uid = _to_text(ds.get("StudyInstanceUID"))
    result.accession_no = _to_text(ds.get("AccessionNumber"))
    result.modality = _to_text(ds.get("Modality"))
    result.body_part = _to_text(ds.get("BodyPartExamined"))
    result.view_position = _to_text(ds.get("ViewPosition"))

    study_date = _parse_dicom_date(ds.get("StudyDate"))
    if study_date is not None:
        clock = _parse_dicom_time(ds.get("StudyTime")) or (0, 0, 0)
        result.study_datetime = datetime(
            study_date.year, study_date.month, study_date.day, *clock
        )

    result.device_name = _to_text(ds.get("ManufacturerModelName")) or _to_text(
        ds.get("Manufacturer")
    )
    result.device_serial = _to_text(ds.get("DeviceSerialNumber"))
    result.institution = _to_text(ds.get("InstitutionName"))

    if result.width is None or result.height is None:
        result.warnings.append("DICOM 未提供行列信息")
    return result


def _probe_raster(path: Path) -> ProbeResult:
    try:
        with Image.open(path) as img:
            width, height = img.size
    except Exception as exc:  # noqa: BLE001
        raise CorruptImageError(f"影像解析失败：{exc}") from exc

    # PNG 分支没有任何 DICOM 标签，患者与检查信息由调用方从表单补齐
    return ProbeResult(
        file_format=path.suffix.lower().lstrip("."),
        width=width,
        height=height,
        bits_allocated=8,
    )


def probe(path: str | Path) -> ProbeResult:
    """按后缀分派解析。DICOM 走 pydicom，位图走 Pillow。"""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix in DICOM_SUFFIXES:
        return _probe_dicom(path)
    if suffix in RASTER_SUFFIXES:
        return _probe_raster(path)
    raise UnsupportedFormatError(f"不支持的影像格式：{suffix or '(无后缀)'}")


def _window_to_uint8(
    array: np.ndarray,
    center: float | None,
    width: float | None,
    invert: bool = False,
) -> np.ndarray:
    """把原始像素按窗宽窗位映射到 0-255。

    窗参数缺失时用 1% / 99% 分位作为边界，比 min/max 稳，
    可避免个别坏点把整幅影像压成一片灰。
    """
    data = array.astype(np.float32, copy=False)

    if width is None or width <= 0:
        low = float(np.percentile(data, 1))
        high = float(np.percentile(data, 99))
        if high - low < 1e-6:
            low, high = float(data.min()), float(data.max())
    else:
        if center is None:
            center = (float(data.min()) + float(data.max())) / 2.0
        low = center - width / 2.0
        high = center + width / 2.0

    if high - low < 1e-6:
        # 整幅同值时直接给中灰，避免除零
        return np.full_like(data, 128, dtype=np.uint8)

    scaled = np.clip((data - low) / (high - low), 0.0, 1.0) * 255.0
    scaled = scaled.astype(np.uint8)
    if invert:
        scaled = 255 - scaled
    return scaled


def load_display_image(
    path: str | Path,
    window_center: float | None = None,
    window_width: float | None = None,
) -> Image.Image:
    """读取为可直接预览的 8 位灰度图。

    显式传入 window 参数时优先使用（前端调节窗宽窗位后重新请求缩略图），
    否则回退到 DICOM 自带窗值，再回退到分位数拉伸。
    """
    path = Path(path)
    suffix = path.suffix.lower()

    if suffix in DICOM_SUFFIXES:
        try:
            ds = pydicom.dcmread(str(path))
            array = ds.pixel_array
        except Exception as exc:  # noqa: BLE001
            raise CorruptImageError(f"DICOM 像素读取失败：{exc}") from exc

        if array.ndim > 2:
            # 多帧或彩色，取首帧灰度
            array = array[0] if array.ndim == 3 else array[..., 0]

        center = window_center if window_center is not None else _to_float(
            ds.get("WindowCenter")
        )
        width = window_width if window_width is not None else _to_float(ds.get("WindowWidth"))
        photometric = _to_text(ds.get("PhotometricInterpretation")) or ""
        gray = _window_to_uint8(array, center, width, invert=photometric == "MONOCHROME1")
        return Image.fromarray(gray, mode="L")

    if suffix in RASTER_SUFFIXES:
        try:
            with Image.open(path) as img:
                return img.convert("L")
        except Exception as exc:  # noqa: BLE001
            raise CorruptImageError(f"影像读取失败：{exc}") from exc

    raise UnsupportedFormatError(f"不支持的影像格式：{suffix or '(无后缀)'}")


def save_preview(
    src: str | Path,
    dst: str | Path,
    max_size: int = 256,
    window_center: float | None = None,
    window_width: float | None = None,
) -> tuple[int, int]:
    """生成等比缩放后的灰度预览（缩略图或缓存），返回实际尺寸。"""
    image = load_display_image(src, window_center, window_width)
    # 胸片是长宽比敏感的图像，用 thumbnail 等比缩放，不拉伸解剖结构
    image.thumbnail((max_size, max_size), Image.Resampling.LANCZOS)

    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    image.save(dst, format="PNG", optimize=True)
    return image.size


def make_thumbnail(src: str | Path, dst: str | Path) -> tuple[int, int]:
    return save_preview(src, dst, max_size=256)


def make_cache(src: str | Path, dst: str | Path, size: int = 512) -> tuple[int, int]:
    return save_preview(src, dst, max_size=size)


# ---------------------------------------------------------------- 原始像素提取
#
# 服务端渲染窗宽窗位的根本缺陷：前端每拖一次滑块都要发一次请求，
# 网络一慢调窗就跟手性全无。把原始灰度一次性交给前端、在浏览器本地
# 重算窗值，调窗就是纯本地计算，零延迟。
#
# 统一输出 int16：DICOM 的 12~16bit 与 PNG 的 8bit 在前端走同一条
# 映射路径，前端不需要按格式分叉。值域超出 int16 的场景（CT 的 HU
# 可能到 ±30000 之外）在此截断——本系统只处理胸片 CR/DX，不会触及。


def extract_gray16(path: str | Path) -> tuple[np.ndarray, dict]:
    """提取原始灰度（应用 Rescale 后、未加窗、未反转），返回 (int16 数组, 元数据)。

    三个刻意的设计决定：

    1. 不做窗宽窗位——窗值是前端实时算的，服务端加窗等于白传；
    2. 不做 MONOCHROME1 反转——反转属于显示层（presentation LUT），
       应发生在 VOI 映射之后，由前端完成，否则窗值的语义会被破坏；
    3. 应用 RescaleSlope/Intercept——窗宽窗位定义在标定值上而不是存储值上，
       不做这一步，设备标定不为 1/0 的影像窗值会整体偏移。
    """
    path = Path(path)
    suffix = path.suffix.lower()

    if suffix in DICOM_SUFFIXES:
        try:
            ds = pydicom.dcmread(str(path))
            array = ds.pixel_array
        except Exception as exc:  # noqa: BLE001
            raise CorruptImageError(f"DICOM 像素读取失败：{exc}") from exc

        if array.ndim > 2:
            array = array[0] if array.ndim == 3 else array[..., 0]

        slope = float(_first(ds.get("RescaleSlope")) or 1.0)
        intercept = float(_first(ds.get("RescaleIntercept")) or 0.0)
        data = array.astype(np.float32) * slope + intercept

        center = _to_float(ds.get("WindowCenter"))
        width = _to_float(ds.get("WindowWidth"))
        meta = {
            "invert": (_to_text(ds.get("PhotometricInterpretation")) or "") == "MONOCHROME1",
            "default_center": center,
            "default_width": width,
        }
    elif suffix in RASTER_SUFFIXES:
        try:
            with Image.open(path) as img:
                data = np.asarray(img.convert("L"), dtype=np.float32)
        except Exception as exc:  # noqa: BLE001
            raise CorruptImageError(f"影像读取失败：{exc}") from exc

        meta = {"invert": False, "default_center": None, "default_width": None}
    else:
        raise UnsupportedFormatError(f"不支持的影像格式：{suffix or '(无后缀)'}")

    if data.size == 0:
        raise CorruptImageError("影像像素为空")

    # 默认窗值交给分位数拉伸：比 min/max 稳，坏点不会把窗撑爆。
    # 这个值只用于前端滑块的初始位置与「复位」，不参与后续调窗。
    low = float(np.percentile(data, 0.5))
    high = float(np.percentile(data, 99.5))
    meta["data_low"] = low
    meta["data_high"] = high
    if meta["default_center"] is None or meta["default_width"] is None:
        if high - low < 1e-6:
            low, high = float(data.min()), float(data.max())
        meta["default_center"] = (low + high) / 2.0
        meta["default_width"] = max(high - low, 1.0)

    clipped = np.clip(data, -32768, 32767).astype(np.int16)
    meta["width"] = int(clipped.shape[1])
    meta["height"] = int(clipped.shape[0])
    return clipped, meta
