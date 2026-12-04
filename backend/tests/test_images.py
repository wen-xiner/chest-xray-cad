"""影像数据管理模块验证用例。

运行：
    python -m unittest tests.test_images -v

覆盖：DICOM 上传自动建患者/检查、PNG 缺标识拒收、重复跳过、
组合检索与分页、缩略图与原图流、质量初检、删除、权限拦截。
"""

from __future__ import annotations

import io
import shutil
import unittest

from tests import SAMPLE_DIR, TEST_DB, TEST_STORAGE

from fastapi.testclient import TestClient  # noqa: E402

from app.db.init_db import init_db  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.patient import ImageRecord, Patient, Study  # noqa: E402
from app.models.user import Role, User  # noqa: E402
from app.core.security import hash_password  # noqa: E402
from tests.fixtures import make_test_dicom, make_test_png  # noqa: E402

LOGIN = {"username": "admin", "password": "Admin@12345"}


class ImageModuleTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        TEST_DB.unlink(missing_ok=True)
        shutil.rmtree(TEST_STORAGE, ignore_errors=True)
        TEST_STORAGE.mkdir(parents=True, exist_ok=True)
        init_db()

        cls.client = TestClient(app)
        cls.dicom_path = make_test_dicom(SAMPLE_DIR / "upload_ok.dcm", patient_id="P1001")
        cls.dicom_path2 = make_test_dicom(
            SAMPLE_DIR / "upload_second.dcm",
            patient_id="P1001",
            accession_no="ACC0002",
            view_position="AP",
            study_date="20260215",
            size=200,
        )
        cls.png_path = make_test_png(SAMPLE_DIR / "upload_plain.png")
        cls._seed_limited_user()

        token = cls.client.post("/api/v1/auth/login", json=LOGIN).json()["access_token"]
        cls.headers = {"Authorization": f"Bearer {token}"}

    @classmethod
    def tearDownClass(cls) -> None:
        from app.db.session import engine

        engine.dispose()

    @classmethod
    def _seed_limited_user(cls) -> None:
        """只有查看权限、没有上传/初检/删除权限的账号，用于验证鉴权。"""
        with SessionLocal() as db:
            if db.query(User).filter(User.username == "viewer").first():
                return
            viewer = User(
                username="viewer",
                password_hash=hash_password("Viewer@12345"),
                real_name="只读用户",
                is_active=True,
            )
            role = Role(
                code="viewer",
                name="只读",
                description="仅有查看权限",
            )
            role.permissions = [
                p for p in db.query(Role).filter(Role.code == "radiologist").one().permissions
                if p.code == "image:read"
            ]
            viewer.roles = [role]
            db.add(viewer)
            db.commit()

    # ---- 工具 ----
    def _upload(self, path, headers=None, **form) -> object:
        with open(path, "rb") as fh:
            data = {"file": (path.name, fh, "application/octet-stream")}
            return self.client.post(
                "/api/v1/images/upload",
                files=data,
                data=form,
                headers=headers or self.headers,
            )

    def _first_image_id(self) -> int:
        resp = self.client.get("/api/v1/images", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        items = resp.json()["items"]
        self.assertTrue(items, "列表为空，前面的上传用例可能失败")
        return items[0]["id"]

    # ---- 用例 ----
    def test_01_upload_dicom_creates_patient_and_study(self) -> None:
        resp = self._upload(self.dicom_path)
        self.assertEqual(resp.status_code, 201, resp.text)
        body = resp.json()
        self.assertTrue(body["success"])

        image = body["image"]
        self.assertEqual(image["file_format"], "dicom")
        self.assertEqual((image["width"], image["height"]), (256, 256))
        self.assertEqual(image["bits_allocated"], 16)
        self.assertEqual(image["photometric"], "MONOCHROME2")
        self.assertAlmostEqual(image["window_center"], 2500.0)
        self.assertAlmostEqual(image["window_width"], 4000.0)
        self.assertAlmostEqual(image["pixel_spacing"], 0.143, places=3)
        self.assertEqual(image["quality_status"], "pending")

        # 患者与检查应由 DICOM 标签自动创建
        self.assertIsNotNone(image["patient"])
        self.assertEqual(image["patient"]["patient_no"], "P1001")
        self.assertEqual(image["patient"]["name"], "ZHANG SAN")
        self.assertEqual(image["patient"]["gender"], "M")
        self.assertEqual(image["study"]["view_position"], "PA")
        self.assertEqual(image["study"]["modality"], "CR")
        self.assertIsNotNone(image["study"]["study_date"])

        self.assertIsNotNone(image["thumbnail_url"])
        self.assertIsNotNone(image["pixel_url"])

        # 落库校验
        with SessionLocal() as db:
            self.assertEqual(db.query(Patient).filter(Patient.patient_no == "P1001").count(), 1)
            record = db.query(ImageRecord).filter(ImageRecord.file_name == self.dicom_path.name).first()
            self.assertIsNotNone(record)
            self.assertTrue((TEST_STORAGE / record.file_path).exists(), "原始文件未落盘")
            self.assertTrue((TEST_STORAGE / record.thumbnail_path).exists(), "缩略图未生成")
            self.assertTrue((TEST_STORAGE / record.cache_path).exists(), "缓存未生成")

    def test_02_upload_png_without_patient_rejected(self) -> None:
        resp = self._upload(self.png_path)
        self.assertEqual(resp.status_code, 400, resp.text)
        self.assertIn("患者标识", resp.json()["detail"])

    def test_03_upload_png_with_form_fields(self) -> None:
        resp = self._upload(
            self.png_path,
            patient_no="P2002",
            patient_name="LI SI",
            gender="F",
            study_no="STU-PNG-001",
            study_date="2026-03-05",
            view_position="PA",
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        image = resp.json()["image"]
        self.assertEqual(image["file_format"], "png")
        self.assertEqual(image["patient"]["patient_no"], "P2002")
        self.assertEqual(image["patient"]["name"], "LI SI")
        self.assertEqual(image["study"]["study_no"], "STU-PNG-001")
        self.assertEqual(image["study"]["view_position"], "PA")
        # PNG 没有窗宽窗位，必须留空而不是编造
        self.assertIsNone(image["window_center"])
        self.assertIsNone(image["window_width"])

    def test_04_duplicate_upload_skipped(self) -> None:
        resp = self._upload(self.dicom_path)
        self.assertEqual(resp.status_code, 400, resp.text)
        self.assertIn("已存在", resp.json()["detail"])

    def test_05_second_dicom_same_patient_reuses_patient(self) -> None:
        resp = self._upload(self.dicom_path2)
        self.assertEqual(resp.status_code, 201, resp.text)
        image = resp.json()["image"]
        self.assertEqual(image["patient"]["patient_no"], "P1001")
        self.assertEqual(image["study"]["view_position"], "AP")
        with SessionLocal() as db:
            # 同一患者不应重复建
            self.assertEqual(db.query(Patient).filter(Patient.patient_no == "P1001").count(), 1)
            self.assertGreaterEqual(db.query(Study).filter(Study.patient_id == image["patient"]["id"]).count(), 1)

    def test_06_list_and_pagination(self) -> None:
        resp = self.client.get("/api/v1/images", headers=self.headers, params={"page_size": 2})
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertGreaterEqual(body["total"], 3)
        self.assertEqual(len(body["items"]), 2)
        self.assertEqual(body["page"], 1)
        self.assertGreaterEqual(body["pages"], 2)

        page2 = self.client.get(
            "/api/v1/images", headers=self.headers, params={"page_size": 2, "page": 2}
        ).json()
        self.assertNotEqual(
            [i["id"] for i in body["items"]], [i["id"] for i in page2["items"]], "第二页不应重复第一页"
        )

    def test_07_search_by_patient_no(self) -> None:
        resp = self.client.get(
            "/api/v1/images", headers=self.headers, params={"patient_no": "P2002"}
        )
        body = resp.json()
        self.assertEqual(body["total"], 1)
        self.assertEqual(body["items"][0]["patient"]["patient_no"], "P2002")

    def test_08_search_by_view_position(self) -> None:
        resp = self.client.get(
            "/api/v1/images", headers=self.headers, params={"view_position": "AP"}
        )
        body = resp.json()
        self.assertGreaterEqual(body["total"], 1)
        self.assertTrue(all(i["study"]["view_position"] == "AP" for i in body["items"]))

    def test_09_search_by_date_range(self) -> None:
        # 第一张 DICOM 检查日为 2026-01-01，第二张 2026-02-15
        resp = self.client.get(
            "/api/v1/images",
            headers=self.headers,
            params={"start_date": "2026-02-01", "end_date": "2026-02-28"},
        )
        body = resp.json()
        self.assertGreaterEqual(body["total"], 1)
        for item in body["items"]:
            self.assertIsNotNone(item["study"]["study_date"])
            self.assertTrue(item["study"]["study_date"].startswith("2026-02"))

    def test_10_detail_and_not_found(self) -> None:
        image_id = self._first_image_id()
        resp = self.client.get(f"/api/v1/images/{image_id}", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json()["id"], image_id)

        missing = self.client.get("/api/v1/images/999999", headers=self.headers)
        self.assertEqual(missing.status_code, 404)

    def test_11_thumbnail_default_and_windowed(self) -> None:
        image_id = self._first_image_id()

        resp = self.client.get(f"/api/v1/images/{image_id}/thumbnail", headers=self.headers)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.headers["content-type"], "image/png")
        self.assertGreater(len(resp.content), 100)

        # 指定窗宽窗位时应重新渲染，且与默认结果不同
        windowed = self.client.get(
            f"/api/v1/images/{image_id}/thumbnail",
            headers=self.headers,
            params={"window_center": 1000, "window_width": 500},
        )
        self.assertEqual(windowed.status_code, 200)
        self.assertGreater(len(windowed.content), 100)
        self.assertNotEqual(resp.content, windowed.content, "改变窗宽窗位后缩略图应有变化")

    def test_12_pixel_stream(self) -> None:
        image_id = self._first_image_id()
        resp = self.client.get(f"/api/v1/images/{image_id}/pixel", headers=self.headers)
        self.assertEqual(resp.status_code, 200)
        self.assertGreater(len(resp.content), 1000)

    def test_13_quality_update(self) -> None:
        image_id = self._first_image_id()
        resp = self.client.patch(
            f"/api/v1/images/{image_id}/quality",
            headers=self.headers,
            json={"status": "rejected", "note": "体位偏斜，建议重拍"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json()["quality_status"], "rejected")
        self.assertEqual(resp.json()["quality_note"], "体位偏斜，建议重拍")

        # 按质量状态检索应能命中
        listed = self.client.get(
            "/api/v1/images", headers=self.headers, params={"quality_status": "rejected"}
        ).json()
        self.assertTrue(any(i["id"] == image_id for i in listed["items"]))

        # 不合法状态应被拒
        bad = self.client.patch(
            f"/api/v1/images/{image_id}/quality",
            headers=self.headers,
            json={"status": "whatever"},
        )
        self.assertEqual(bad.status_code, 422)

    def test_14_stats(self) -> None:
        resp = self.client.get("/api/v1/images/stats", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertGreaterEqual(body["total"], 3)
        self.assertEqual(body["total"], body["pending"] + body["passed"] + body["rejected"])
        self.assertGreaterEqual(body["today_uploaded"], 1)

    def test_15_permission_denied_for_readonly(self) -> None:
        token = self.client.post(
            "/api/v1/auth/login", json={"username": "viewer", "password": "Viewer@12345"}
        ).json()["access_token"]
        viewer_headers = {"Authorization": f"Bearer {token}"}

        # 只读用户能看列表
        self.assertEqual(self.client.get("/api/v1/images", headers=viewer_headers).status_code, 200)

        # 但不能上传 / 初检 / 删除
        upload = self._upload(self.dicom_path, headers=viewer_headers)
        self.assertEqual(upload.status_code, 403, upload.text)

        image_id = self._first_image_id()
        quality = self.client.patch(
            f"/api/v1/images/{image_id}/quality",
            headers=viewer_headers,
            json={"status": "passed"},
        )
        self.assertEqual(quality.status_code, 403, quality.text)

        delete = self.client.delete(f"/api/v1/images/{image_id}", headers=viewer_headers)
        self.assertEqual(delete.status_code, 403, delete.text)

    def test_16_unauthenticated_rejected(self) -> None:
        self.assertEqual(self.client.get("/api/v1/images").status_code, 401)

    def test_17_delete_removes_files(self) -> None:
        # 单独造一张，避免影响其它用例的计数
        extra = make_test_dicom(SAMPLE_DIR / "to_delete.dcm", patient_id="P9090", accession_no="ACC9090")
        created = self._upload(extra).json()["image"]
        image_id = created["id"]

        with SessionLocal() as db:
            record = db.get(ImageRecord, image_id)
            paths = [TEST_STORAGE / record.file_path, TEST_STORAGE / record.thumbnail_path]
        self.assertTrue(all(p.exists() for p in paths))

        resp = self.client.delete(f"/api/v1/images/{image_id}", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertFalse(any(p.exists() for p in paths), "删除后文件应清理")

        # 库里也不应再查到
        self.assertEqual(
            self.client.get(f"/api/v1/images/{image_id}", headers=self.headers).status_code, 404
        )

    def test_18_batch_upload(self) -> None:
        a = make_test_dicom(SAMPLE_DIR / "batch_a.dcm", patient_id="P3003", accession_no="ACC-A", size=180)
        b = make_test_dicom(SAMPLE_DIR / "batch_b.dcm", patient_id="P3003", accession_no="ACC-B", size=180)

        files = [
            ("files", (a.name, io.BytesIO(a.read_bytes()), "application/octet-stream")),
            ("files", (b.name, io.BytesIO(b.read_bytes()), "application/octet-stream")),
            # 重复投一次，应被跳过而不是报错
            ("files", (a.name, io.BytesIO(a.read_bytes()), "application/octet-stream")),
        ]
        resp = self.client.post(
            "/api/v1/images/batch-upload", files=files, headers=self.headers
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["total"], 3)
        self.assertEqual(body["succeeded"], 2)
        self.assertEqual(body["skipped"], 1)
        self.assertEqual(body["failed"], 0)

    def test_99_raw_pixels_for_local_windowing(self) -> None:
        """前端本地调窗的数据源：gzip int16 + 元数据响应头。

        本接口是调窗本地化的地基：宽度、高度、解压后字节数三者必须自洽，
        否则前端 Int16Array 直接构错形状，整幅影像花屏。
        """
        import gzip

        import numpy as np

        image_id = self._first_image_id()
        resp = self.client.get(f"/api/v1/images/{image_id}/pixels", headers=self.headers)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertIn("octet-stream", resp.headers["content-type"])

        width = int(resp.headers["x-image-width"])
        height = int(resp.headers["x-image-height"])
        self.assertGreater(width, 0)
        self.assertGreater(height, 0)

        array = np.frombuffer(gzip.decompress(resp.content), dtype=np.int16)
        self.assertEqual(array.size, width * height, "像素数与宽高不一致")

        # 复位参数与值域必须存在，前端滑块范围依赖它们
        self.assertIn("x-default-center", resp.headers)
        self.assertIn("x-default-width", resp.headers)
        self.assertIn("x-data-low", resp.headers)

        # 第二次访问命中磁盘缓存，内容一致
        resp2 = self.client.get(f"/api/v1/images/{image_id}/pixels", headers=self.headers)
        self.assertEqual(resp2.status_code, 200)
        self.assertEqual(resp2.content, resp.content)


if __name__ == "__main__":
    unittest.main(verbosity=2)
