"""进程内后台任务队列。

单机原型阶段不引入 Celery/Redis：任务提交到单 worker 线程池顺序执行。
单 worker 是有意的——SQLite 在并发写入下容易 database is locked，
串行处理牺牲一点吞吐换取稳定，换成 MySQL 后可以放开并发。

每个任务在独立 Session 中执行，不共用请求上下文里的会话，
否则请求结束会话关闭会打断后台处理。
"""

from __future__ import annotations

import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Lock

import numpy as np
from PIL import Image

from app.core.config import settings
from app.core.labels import zh_name
from app.db.base import now
from app.db.session import SessionLocal
from app.models.analysis import AnalysisResult, AnalysisTask, Lesion
from app.models.model_version import ModelVersion
from app.models.patient import ImageRecord
from app.services import inference

logger = logging.getLogger(__name__)

RESULT_DIR = Path("cache/results")


def _upsample(values: np.ndarray, size: tuple[int, int], nearest: bool = False) -> np.ndarray:
    """把热力图/掩膜放大回原始影像尺寸。

    模型输入是固定尺寸（224），而原始影像尺寸不一；若直接把 224 的热力图
    铺到原图上，非方形影像会出现错位。这里按显示尺寸重采样，保证叠加对齐。
    """
    width, height = size
    if values.shape[:2] == (height, width):
        return values

    if values.dtype == bool:
        image = Image.fromarray(values.astype(np.uint8) * 255, mode="L")
        image = image.resize((width, height), Image.Resampling.NEAREST)
        return np.asarray(image) > 127

    image = Image.fromarray((values * 255).clip(0, 255).astype(np.uint8), mode="L")
    method = Image.Resampling.NEAREST if nearest else Image.Resampling.BILINEAR
    image = image.resize((width, height), method)
    return np.asarray(image, dtype=np.float32) / 255.0


class TaskRunner:
    def __init__(self, max_workers: int = 1) -> None:
        self._executor = ThreadPoolExecutor(
            max_workers=max_workers, thread_name_prefix="analysis-worker"
        )
        self._cancel_requested: set[int] = set()
        self._lock = Lock()

    # ---- 对外 ----
    def submit(self, task_id: int) -> None:
        self._executor.submit(self._run, task_id)

    def request_cancel(self, task_id: int) -> None:
        with self._lock:
            self._cancel_requested.add(task_id)

    def shutdown(self) -> None:
        self._executor.shutdown(wait=False, cancel_futures=True)

    # ---- 内部 ----
    def _is_canceled(self, task_id: int) -> bool:
        with self._lock:
            return task_id in self._cancel_requested

    def _forget(self, task_id: int) -> None:
        with self._lock:
            self._cancel_requested.discard(task_id)

    def _resolve_engine(self, db, task: AnalysisTask) -> inference.InferenceEngine:
        """按模型版本的文件路径选择引擎。

        mock 版本的权重路径为空或文件不存在，走假模型；
        真实版本权重就位后自动切到 ONNX。
        """
        if task.model_version_id:
            version = db.get(ModelVersion, task.model_version_id)
        else:
            version = db.query(ModelVersion).filter(ModelVersion.is_active.is_(True)).first()

        if version is None:
            return inference.get_engine(None)

        weight = settings.model_root / version.file_path if version.file_path else None
        usable = weight if weight is not None and weight.exists() else None
        return inference.get_engine(str(usable) if usable else None, version.input_size)

    def _analyze_one(
        self,
        db,
        task: AnalysisTask,
        engine: inference.InferenceEngine,
        image_id: int,
        threshold: float,
    ) -> AnalysisResult:
        image = db.get(ImageRecord, image_id)
        if image is None:
            raise ValueError(f"影像 {image_id} 不存在")

        source = settings.storage_root / image.file_path
        if not source.exists():
            raise FileNotFoundError(f"影像文件缺失：{image.file_name}")

        prediction = engine.predict(source, threshold)

        # 放大回原图尺寸，前端叠加时不必再做坐标换算
        target_size = (image.width or 224, image.height or 224)
        heatmap = _upsample(prediction.heatmap, target_size) if prediction.heatmap is not None else None
        mask = _upsample(prediction.mask, target_size) if prediction.mask is not None else None

        token = uuid.uuid4().hex
        heat_rel = None
        mask_rel = None
        if heatmap is not None:
            heat_rel = (RESULT_DIR / f"{token}_heat.png").as_posix()
            inference.save_heatmap(heatmap, settings.storage_root / heat_rel)
        if mask is not None:
            mask_rel = (RESULT_DIR / f"{token}_mask.png").as_posix()
            inference.save_mask(mask, settings.storage_root / mask_rel)

        record = AnalysisResult(
            task_id=task.id,
            image_id=image_id,
            model_version_id=task.model_version_id,
            heatmap_path=heat_rel,
            mask_path=mask_rel,
            inference_ms=prediction.inference_ms,
            has_finding=prediction.has_finding,
            summary=prediction.summary(),
        )
        db.add(record)
        db.flush()

        for lesion in prediction.lesions:
            bbox = lesion.bbox or (None, None, None, None)
            db.add(
                Lesion(
                    result_id=record.id,
                    label_code=lesion.code,
                    label_name=zh_name(lesion.code),
                    confidence=lesion.confidence,
                    threshold_used=threshold,
                    bbox_x=bbox[0],
                    bbox_y=bbox[1],
                    bbox_w=bbox[2],
                    bbox_h=bbox[3],
                    area_ratio=lesion.area_ratio,
                )
            )
        db.flush()
        return record

    def _run(self, task_id: int) -> None:
        with SessionLocal() as db:
            task = db.get(AnalysisTask, task_id)
            if task is None or task.status != "pending":
                self._forget(task_id)
                return

            task.status = "running"
            task.started_at = now()
            db.commit()

            try:
                engine = self._resolve_engine(db, task)
                threshold = task.threshold or settings.default_confidence_threshold
                image_ids = list(task.image_ids or [])
                total = max(len(image_ids), 1)

                for index, image_id in enumerate(image_ids, start=1):
                    if self._is_canceled(task_id):
                        task.status = "canceled"
                        task.finished_at = now()
                        db.commit()
                        logger.info("任务 %s 已取消（已完成 %s/%s）", task_id, index - 1, total)
                        return

                    self._analyze_one(db, task, engine, image_id, threshold)
                    task.finished_count = index
                    task.progress = min(int(index * 100 / total), 99)
                    db.commit()

                task.status = "success"
                task.progress = 100
                task.finished_at = now()
                db.commit()
                logger.info("任务 %s 完成，共 %s 张", task_id, total)

            except Exception as exc:  # noqa: BLE001 后台线程必须兜住所有异常
                logger.exception("任务 %s 失败", task_id)
                db.rollback()
                failed = db.get(AnalysisTask, task_id)
                if failed is not None:
                    failed.status = "failed"
                    failed.error_message = str(exc)[:1000]
                    failed.finished_at = now()
                    db.commit()
            finally:
                self._forget(task_id)


# 全局单实例：线程池随进程生命周期存在
task_runner = TaskRunner()
