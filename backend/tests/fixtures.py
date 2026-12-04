"""测试用影像样本生成。

不依赖外部数据集：构造一个最小的合法 DICOM（带患者/检查/窗宽窗位标签）
和一张 PNG，用于验证双分支读取、元数据解析与缩略图生成。
"""

from __future__ import annotations

from pathlib import Path

import numpy as np
import pydicom
from PIL import Image
from pydicom.dataset import FileDataset, FileMetaDataset
from pydicom.uid import ExplicitVRLittleEndian, generate_uid

# CT Image Storage，仅作为合法的 SOP Class 占位
_SOP_CLASS_UID = "1.2.840.10008.5.1.4.1.1.2"


def _synthetic_chest(size: int = 256) -> np.ndarray:
    """造一张中间亮、四周暗的灰度图，模拟胸片的亮度分布。"""
    yy, xx = np.mgrid[0:size, 0:size]
    cy = cx = size / 2.0
    radius = np.sqrt((yy - cy) ** 2 + (xx - cx) ** 2)
    # 中心 4000，边缘衰减到约 500，范围落在 12bit 内
    values = 4000.0 * np.exp(-(radius**2) / (2 * (size * 0.32) ** 2)) + 500.0
    return values.astype(np.uint16)


def make_test_dicom(
    path: Path,
    patient_id: str = "P0001",
    patient_name: str = "ZHANG^SAN",
    study_uid: str | None = None,
    accession_no: str = "ACC0001",
    study_date: str = "20260101",
    view_position: str = "PA",
    size: int = 256,
) -> Path:
    """生成一个带完整标签的 DICOM 文件。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    array = _synthetic_chest(size)

    file_meta = FileMetaDataset()
    file_meta.MediaStorageSOPClassUID = _SOP_CLASS_UID
    file_meta.MediaStorageSOPInstanceUID = generate_uid()
    file_meta.TransferSyntaxUID = ExplicitVRLittleEndian
    file_meta.ImplementationClassUID = generate_uid()

    ds = FileDataset(str(path), {}, file_meta=file_meta, preamble=b"\0" * 128)

    ds.PatientID = patient_id
    ds.PatientName = patient_name
    ds.PatientSex = "M"
    ds.PatientBirthDate = "19800101"

    ds.StudyInstanceUID = study_uid or generate_uid()
    ds.AccessionNumber = accession_no
    ds.StudyDate = study_date
    ds.StudyTime = "093000"
    ds.Modality = "CR"
    ds.BodyPartExamined = "CHEST"
    ds.ViewPosition = view_position

    ds.Manufacturer = "UnitTest"
    ds.ManufacturerModelName = "CR-9000"
    ds.DeviceSerialNumber = "SN-0001"
    ds.InstitutionName = "Test Hospital"

    ds.Rows = array.shape[0]
    ds.Columns = array.shape[1]
    ds.SamplesPerPixel = 1
    ds.PhotometricInterpretation = "MONOCHROME2"
    ds.BitsAllocated = 16
    ds.BitsStored = 12
    ds.HighBit = 11
    ds.PixelRepresentation = 0
    ds.WindowCenter = 2500
    ds.WindowWidth = 4000
    ds.PixelSpacing = [0.143, 0.143]

    ds.PixelData = array.tobytes()
    ds.save_as(str(path), enforce_file_format=True)
    return path


def make_test_png(path: Path, size: int = 256) -> Path:
    """生成一张 PNG，模拟 ChestX-ray14 这类预处理后的数据集影像。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    array = _synthetic_chest(size)
    gray = (array.astype(np.float32) / array.max() * 255).astype(np.uint8)
    Image.fromarray(gray, mode="L").save(path, format="PNG")
    return path


if __name__ == "__main__":
    out = Path(__file__).resolve().parent / "_samples"
    print(make_test_dicom(out / "sample.dcm"))
    print(make_test_png(out / "sample.png"))
    ds = pydicom.dcmread(str(out / "sample.dcm"))
    print("DICOM 校验:", ds.PatientID, ds.Rows, ds.Columns, ds.pixel_array.shape)
