"""智能分析模块验证用例。

运行：
    python -m unittest tests.test_analyses -v

覆盖：单张/批量任务从提交到完成、进度推进、结果与病灶落库、
热力图与掩膜文件生成、同尺寸校验、可复现性、驳回影像拦截、
取消任务、权限拦截。
"""

from __future__ import annotations

import io
import shutil
import time
import unittest

from tests import SAMPLE_DIR, TEST_DB, TEST_STORAGE

from fastapi.testclient import TestClient  # noqa: E402

from app.core.labels import BBOX_LABEL_CODES, LABEL_CODES  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.analysis import AnalysisResult, AnalysisTask, Lesion  # noqa: E402
from app.models.model_version import ModelVersion  # noqa: E402
from app.models.patient import ImageRecord  # noqa: E402
from tests.fixtures import make_test_dicom  # noqa: E402

LOGIN = {"username": "admin", "password": "Admin@12345"}
TERMINAL = {"success", "failed", "canceled"}


class AnalysisModuleTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        TEST_DB.unlink(missing_ok=True)
        shutil.rmtree(TEST_STORAGE, ignore_errors=True)
        TEST_STORAGE.mkdir(parents=True, exist_ok=True)
        init_db()

        cls.client = TestClient(app)
        token = cls.client.post("/api/v1/auth/login", json=LOGIN).json()["access_token"]
        cls.headers = {"Authorization": f"Bearer {token}"}
        cls.image_ids = cls._upload_samples()

    @classmethod
    def tearDownClass(cls) -> None:
        # 等后台任务全部结束，避免删库时 worker 仍在写
        deadline = time.time() + 10
        while time.time() < deadline:
            with SessionLocal() as db:
                active = (
                    db.query(AnalysisTask)
                    .filter(AnalysisTask.status.in_(["pending", "running"]))
                    .count()
                )
            if active == 0:
                break
            time.sleep(0.05)
        from app.db.session import engine

        engine.dispose()

    @classmethod
    def _upload_samples(cls) -> list[int]:
        ids = []
        specs = [
            ("an_01.dcm", "PA001", "ACC1001", "20260110", "PA"),
            ("an_02.dcm", "PA001", "ACC1002", "20260111", "AP"),
            ("an_03.dcm", "PA002", "ACC1003", "20260112", "PA"),
        ]
        for name, patient, accession, study_date, view in specs:
            path = make_test_dicom(
                SAMPLE_DIR / name,
                patient_id=patient,
                accession_no=accession,
                study_date=study_date,
                view_position=view,
            )
            with open(path, "rb") as fh:
                resp = cls.client.post(
                    "/api/v1/images/upload",
                    files={"file": (path.name, fh, "application/octet-stream")},
                    headers=cls.headers,
                )
            assert resp.status_code == 201, resp.text
            ids.append(resp.json()["image"]["id"])
        return ids

    # ---- 工具 ----
    def _create(self, image_ids: list[int], threshold: float | None = 0.05, **extra):
        payload = {"image_ids": image_ids}
        if threshold is not None:
            payload["threshold"] = threshold
        payload.update(extra)
        return self.client.post("/api/v1/analyses", json=payload, headers=self.headers)

    def _wait(self, task_id: int, timeout: float = 25.0) -> dict:
        deadline = time.time() + timeout
        detail = {}
        while time.time() < deadline:
            resp = self.client.get(f"/api/v1/analyses/{task_id}", headers=self.headers)
            self.assertEqual(resp.status_code, 200, resp.text)
            detail = resp.json()
            if detail["status"] in TERMINAL:
                return detail
            time.sleep(0.05)
        self.fail(f"任务 {task_id} 在 {timeout}s 内未结束，最后状态 {detail.get('status')}")

    def _run(self, image_ids: list[int], threshold: float | None = 0.05) -> dict:
        """提交并等待任务结束，返回完成后的详情。"""
        resp = self._create(image_ids, threshold)
        self.assertEqual(resp.status_code, 202, resp.text)
        return self._wait(resp.json()["id"])

    # ---- 用例 ----
    def test_01_mock_model_version_seeded(self) -> None:
        resp = self.client.get("/api/v1/analyses/model-versions", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        versions = resp.json()
        self.assertTrue(versions, "应有 mock 模型版本")
        active = [v for v in versions if v["is_active"]]
        self.assertEqual(len(active), 1, "应只有一个启用版本")
        self.assertEqual(active[0]["framework"], "mock")

    def test_02_single_task_runs_to_success(self) -> None:
        resp = self._create([self.image_ids[0]])
        self.assertEqual(resp.status_code, 202, resp.text)
        task = resp.json()
        self.assertEqual(task["task_type"], "single")
        self.assertEqual(task["total_count"], 1)
        self.assertIsNotNone(task["model_version_id"])

        done = self._wait(task["id"])
        self.assertEqual(done["status"], "success", done.get("error_message"))
        self.assertEqual(done["progress"], 100)
        self.assertEqual(done["finished_count"], 1)
        self.assertEqual(len(done["results"]), 1)

        result = done["results"][0]
        self.assertEqual(result["image_id"], self.image_ids[0])
        self.assertIsNotNone(result["inference_ms"])
        self.assertTrue(result["summary"])
        self.assertIsNotNone(result["heatmap_url"])
        self.assertIsNotNone(result["mask_url"])

    def test_03_lesion_labels_are_valid(self) -> None:
        """病灶标签必须来自统一标签体系，否则报告与统计会对不上。"""
        done = self._run([self.image_ids[0]], threshold=0.02)
        self.assertEqual(done["status"], "success")
        for lesion in done["results"][0]["lesions"]:
            self.assertIn(lesion["label_code"], LABEL_CODES)
            self.assertTrue(lesion["label_name"], "病灶应带中文名供展示")
            self.assertIsNotNone(lesion["threshold_used"])

    def _last_task_id(self) -> int:
        with SessionLocal() as db:
            task = db.query(AnalysisTask).order_by(AnalysisTask.id.desc()).first()
        return task.id

    def test_04_low_threshold_produces_lesions(self) -> None:
        done = self._run([self.image_ids[1]], threshold=0.02)
        self.assertEqual(done["status"], "success")
        result = done["results"][0]
        self.assertTrue(result["lesions"], "低阈值下应产出病灶条目")
        self.assertTrue(result["has_finding"])

        for lesion in result["lesions"]:
            self.assertIn(lesion["label_code"], BBOX_LABEL_CODES, "只有支持定位的类别才给 bbox")
            self.assertGreaterEqual(lesion["confidence"], 0.02)
            self.assertIsNotNone(lesion["bbox_x"], "病灶应带定位框")
            self.assertGreater(lesion["bbox_w"], 0)
            self.assertGreater(lesion["bbox_h"], 0)
            # 归一化坐标必须落在 0-1
            self.assertLessEqual(lesion["bbox_x"] + lesion["bbox_w"], 1.0001)
            self.assertLessEqual(lesion["bbox_y"] + lesion["bbox_h"], 1.0001)

    def test_05_high_threshold_yields_no_finding(self) -> None:
        done = self._run([self.image_ids[2]], threshold=1.0)
        self.assertEqual(done["status"], "success")
        result = done["results"][0]
        self.assertEqual(result["lesions"], [], "阈值 1.0 时不应有病灶")
        self.assertFalse(result["has_finding"])
        self.assertIn("未见", result["summary"])
        # 即使无阳性，仍应给出热力图供医师查看关注区域
        self.assertIsNotNone(result["heatmap_url"])

    def test_06_result_files_exist_and_match_source_size(self) -> None:
        done = self._run([self.image_ids[0]], threshold=0.05)
        result = done["results"][0]

        with SessionLocal() as db:
            record = db.get(AnalysisResult, result["id"])
            image = db.get(ImageRecord, record.image_id)
            heat = TEST_STORAGE / record.heatmap_path
            mask = TEST_STORAGE / record.mask_path
            source_size = (image.width, image.height)

        self.assertTrue(heat.exists(), "热力图文件未生成")
        self.assertTrue(mask.exists(), "掩膜文件未生成")

        from PIL import Image

        with Image.open(heat) as img:
            self.assertEqual(img.size, source_size, "热力图应与原图同尺寸，否则叠加会错位")
        with Image.open(mask) as img:
            self.assertEqual(img.size, source_size)

    def test_07_heatmap_and_mask_are_downloadable(self) -> None:
        done = self._run([self.image_ids[0]], threshold=0.05)
        result = done["results"][0]

        heat = self.client.get(result["heatmap_url"], headers=self.headers)
        self.assertEqual(heat.status_code, 200)
        self.assertEqual(heat.headers["content-type"], "image/png")
        self.assertGreater(len(heat.content), 200)

        mask = self.client.get(result["mask_url"], headers=self.headers)
        self.assertEqual(mask.status_code, 200)
        self.assertGreater(len(mask.content), 100)

    def test_08_batch_task_progresses_and_completes(self) -> None:
        resp = self._create(self.image_ids, threshold=0.05)
        self.assertEqual(resp.status_code, 202, resp.text)
        task = resp.json()
        self.assertEqual(task["task_type"], "batch")
        self.assertEqual(task["total_count"], len(self.image_ids))

        done = self._wait(task["id"])
        self.assertEqual(done["status"], "success", done.get("error_message"))
        self.assertEqual(done["progress"], 100)
        self.assertEqual(done["finished_count"], len(self.image_ids))
        self.assertEqual(len(done["results"]), len(self.image_ids))
        self.assertEqual(
            sorted(r["image_id"] for r in done["results"]), sorted(self.image_ids)
        )

    def test_09_same_image_is_reproducible(self) -> None:
        """同一张影像两次推理结果必须一致，否则无法做回归对比。"""
        first = self._run([self.image_ids[0]], threshold=0.02)
        second = self._run([self.image_ids[0]], threshold=0.02)

        def snapshot(detail):
            result = detail["results"][0]
            return [
                (lesion["label_code"], round(lesion["confidence"], 6))
                for lesion in sorted(result["lesions"], key=lambda x: x["label_code"])
            ]

        self.assertEqual(snapshot(first), snapshot(second), "同图两次推理结果应完全一致")

    def test_10_missing_image_rejected(self) -> None:
        resp = self._create([999999])
        self.assertEqual(resp.status_code, 404, resp.text)
        self.assertIn("影像不存在", resp.json()["detail"])

    def test_11_empty_image_ids_rejected(self) -> None:
        resp = self._create([])
        self.assertEqual(resp.status_code, 422, resp.text)

    def test_12_rejected_quality_image_blocked(self) -> None:
        path = make_test_dicom(SAMPLE_DIR / "an_rejected.dcm", patient_id="PA900", accession_no="ACC900")
        with open(path, "rb") as fh:
            image = self.client.post(
                "/api/v1/images/upload",
                files={"file": (path.name, fh, "application/octet-stream")},
                headers=self.headers,
            ).json()["image"]

        self.client.patch(
            f"/api/v1/images/{image['id']}/quality",
            headers=self.headers,
            json={"status": "rejected", "note": "体位不正"},
        )

        resp = self._create([image["id"]])
        self.assertEqual(resp.status_code, 400, resp.text)
        self.assertIn("驳回", resp.json()["detail"])

        # 改为通过后即可分析
        self.client.patch(
            f"/api/v1/images/{image['id']}/quality",
            headers=self.headers,
            json={"status": "passed"},
        )
        created = self._create([image["id"]])
        self.assertEqual(created.status_code, 202)
        self._wait(created.json()["id"])

    def test_13_task_list_and_filter(self) -> None:
        resp = self.client.get("/api/v1/analyses", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertGreaterEqual(body["total"], 3)
        self.assertTrue(all("status" in item for item in body["items"]))

        filtered = self.client.get(
            "/api/v1/analyses", headers=self.headers, params={"status": "success"}
        ).json()
        self.assertTrue(all(item["status"] == "success" for item in filtered["items"]))

    def test_14_results_by_image(self) -> None:
        self._run([self.image_ids[0]], threshold=0.05)
        resp = self.client.get(
            f"/api/v1/analyses/images/{self.image_ids[0]}/results", headers=self.headers
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        rows = resp.json()
        self.assertGreaterEqual(len(rows), 2, "同一影像应有多次历史结果")
        # 最新在前
        self.assertGreater(rows[0]["id"], rows[-1]["id"])

    def test_15_cancel_finished_task_rejected(self) -> None:
        done = self._run([self.image_ids[0]])
        resp = self.client.post(
            f"/api/v1/analyses/{done['id']}/cancel", headers=self.headers
        )
        self.assertEqual(resp.status_code, 400, resp.text)
        self.assertIn("无法取消", resp.json()["detail"])

    def test_16_cancel_pending_task(self) -> None:
        """把任务直接置为 pending 再取消，验证未开始的任务可立即取消。"""
        with SessionLocal() as db:
            version = (
                db.query(ModelVersion).filter(ModelVersion.is_active.is_(True)).first()
            )
            task = AnalysisTask(
                task_type="batch",
                status="pending",
                model_version_id=version.id,
                image_ids=self.image_ids,
                threshold=0.5,
                total_count=len(self.image_ids),
            )
            db.add(task)
            db.commit()
            task_id = task.id

        resp = self.client.post(f"/api/v1/analyses/{task_id}/cancel", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json()["status"], "canceled")

    def test_17_permission_denied(self) -> None:
        from app.core.security import hash_password
        from app.models.user import Role, User

        with SessionLocal() as db:
            if not db.query(User).filter(User.username == "tech_only").first():
                user = User(
                    username="tech_only",
                    password_hash=hash_password("Tech@12345"),
                    real_name="仅上传",
                    is_active=True,
                )
                role = Role(code="tech_only", name="仅上传")
                role.permissions = [
                    p
                    for r in db.query(Role).filter(Role.code == "technician").all()
                    for p in r.permissions
                    if p.code == "image:upload"
                ]
                user.roles = [role]
                db.add(user)
                db.commit()

        token = self.client.post(
            "/api/v1/auth/login", json={"username": "tech_only", "password": "Tech@12345"}
        ).json()["access_token"]
        headers = {"Authorization": f"Bearer {token}"}

        create = self.client.post(
            "/api/v1/analyses", json={"image_ids": [self.image_ids[0]]}, headers=headers
        )
        self.assertEqual(create.status_code, 403, create.text)

        read = self.client.get("/api/v1/analyses", headers=headers)
        self.assertEqual(read.status_code, 403, read.text)

    def test_18_unauthenticated_rejected(self) -> None:
        self.assertEqual(self.client.get("/api/v1/analyses").status_code, 401)

    def test_19_task_detail_not_found(self) -> None:
        self.assertEqual(
            self.client.get("/api/v1/analyses/999999", headers=self.headers).status_code, 404
        )


if __name__ == "__main__":
    unittest.main(verbosity=2)
