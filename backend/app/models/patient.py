"""患者、影像检查与影像文件。

方案第四节的数据层要求：影像原始文件独立存储，库里只记路径与元数据，
避免大对象直接入库导致的性能问题。这里的 file_path 为相对 STORAGE_ROOT 的路径。
"""

from datetime import date, datetime

from sqlalchemy import Date, DateTime, Float, ForeignKey, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base, TimestampMixin


class Patient(Base, TimestampMixin):
    """患者主索引，院内以 patient_no 唯一标识。"""

    __tablename__ = "patients"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(64), nullable=False)
    gender: Mapped[str | None] = mapped_column(String(8), comment="M / F / O")
    birth_date: Mapped[date | None] = mapped_column(Date)
    remark: Mapped[str | None] = mapped_column(Text)

    studies: Mapped[list["Study"]] = relationship(back_populates="patient")


class Study(Base, TimestampMixin):
    """一次影像检查。

    view_position 记录 PA / AP，胸片两种体位的肺野形状与放大率不同，
    混在一起统计会引入偏差，因此单独成列而不塞进 remark。
    """

    __tablename__ = "studies"

    id: Mapped[int] = mapped_column(primary_key=True)
    patient_id: Mapped[int] = mapped_column(
        ForeignKey("patients.id", ondelete="CASCADE"), nullable=False, index=True
    )
    study_no: Mapped[str] = mapped_column(String(64), unique=True, nullable=False, index=True)
    modality: Mapped[str] = mapped_column(String(16), default="CR", comment="CR / DX")
    body_part: Mapped[str | None] = mapped_column(String(32), default="CHEST")
    study_date: Mapped[datetime | None] = mapped_column(DateTime, index=True)
    view_position: Mapped[str | None] = mapped_column(String(8), comment="PA / AP / LL")
    device_name: Mapped[str | None] = mapped_column(String(64))
    device_serial: Mapped[str | None] = mapped_column(String(64))
    institution: Mapped[str | None] = mapped_column(String(128))
    accession_no: Mapped[str | None] = mapped_column(String(64), comment="检查申请号")

    patient: Mapped[Patient] = relationship(back_populates="studies")
    images: Mapped[list["ImageRecord"]] = relationship(
        back_populates="study", cascade="all, delete-orphan"
    )


class ImageRecord(Base, TimestampMixin):
    """单幅影像。

    file_format 区分 dicom 与 png：院内上传为 DICOM，公开数据集
    （如 ChestX-ray14）为预处理后的 PNG，两者走不同的读取分支。
    DICOM 专属字段对 PNG 留空，不臆造窗宽窗位。
    """

    __tablename__ = "images"

    id: Mapped[int] = mapped_column(primary_key=True)
    study_id: Mapped[int] = mapped_column(
        ForeignKey("studies.id", ondelete="CASCADE"), nullable=False, index=True
    )
    file_path: Mapped[str] = mapped_column(String(512), nullable=False, comment="相对存储根目录")
    file_name: Mapped[str] = mapped_column(String(255), nullable=False)
    file_format: Mapped[str] = mapped_column(String(16), default="dicom", comment="dicom / png")
    file_size: Mapped[int | None] = mapped_column(Integer, comment="字节")

    # ---- 像素与显示参数 ----
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    bits_allocated: Mapped[int | None] = mapped_column(Integer)
    photometric: Mapped[str | None] = mapped_column(
        String(32), comment="MONOCHROME1 / MONOCHROME2"
    )
    window_center: Mapped[float | None] = mapped_column(Float)
    window_width: Mapped[float | None] = mapped_column(Float)
    pixel_spacing: Mapped[float | None] = mapped_column(Float, comment="mm/px，单一值近似")

    # ---- 派生与状态 ----
    thumbnail_path: Mapped[str | None] = mapped_column(String(512))
    cache_path: Mapped[str | None] = mapped_column(String(512), comment="小尺寸缓存文件")
    quality_status: Mapped[str] = mapped_column(
        String(16), default="pending", comment="pending / passed / rejected，技师初检"
    )
    quality_note: Mapped[str | None] = mapped_column(String(255))
    uploaded_by: Mapped[int | None] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    uploaded_at: Mapped[datetime | None] = mapped_column(DateTime)

    study: Mapped[Study] = relationship(back_populates="images")
