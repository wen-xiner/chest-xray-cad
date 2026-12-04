"""模型版本管理接口验证用例。

运行：
    python -m unittest tests.test_model_admin -v

覆盖：版本登记（JSON 契约 + 文件上传）、路径越界拦截、全局唯一启用、
回退、按类别阈值（单改与批量）、权限拦截、审计留痕。

模型文件用假字节即可：接口只校验「路径合法 + 文件存在」，
不解析 ONNX 内容（那是推理引擎启动时的事）。
"""

from __future__ import annotations

import json
import shutil
import unittest

from tests import TEST_DB, TEST_STORAGE

from fastapi.testclient import TestClient  # noqa: E402

from app.db.init_db import init_db  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.audit import AuditLog  # noqa: E402
from app.models.model_version import ModelVersion  # noqa: E402
from app.models.user import User  # noqa: E402

ADMIN = {"username": "admin", "password": "Admin@12345"}


def _make_model_file(relative: str, size: int = 1024) -> None:
    path = TEST_STORAGE / relative
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"\x00" * size)


class ModelAdminTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        TEST_DB.unlink(missing_ok=True)
        shutil.rmtree(TEST_STORAGE, ignore_errors=True)
        TEST_STORAGE.mkdir(parents=True, exist_ok=True)
        init_db()

        cls.client = TestClient(app)
        cls.admin_h = cls._auth(ADMIN)
        cls.tech_h = cls._auth({"username": "tech", "password": "Passw0rd@1"})
        with SessionLocal() as db:
            cls.admin_id = db.query(User).filter(User.username == "admin").one().id

    @classmethod
    def tearDownClass(cls) -> None:
        from app.db.session import engine

        engine.dispose()

    @classmethod
    def _auth(cls, cred: dict) -> dict:
        if cred["username"] != "admin" and cred.get("_created") is not True:
            resp = cls.client.post("/api/v1/users", json={
                "username": cred["username"],
                "password": cred["password"],
                "real_name": cred["username"],
                "role_codes": ["technician"],
            }, headers=cls._admin_header())
            assert resp.status_code == 201, resp.text
            cred["_created"] = True
        resp = cls.client.post("/api/v1/auth/login", json=cred)
        assert resp.status_code == 200, resp.text
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    @classmethod
    def _admin_header(cls) -> dict:
        resp = cls.client.post("/api/v1/auth/login", json=ADMIN)
        assert resp.status_code == 200
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    def _register(self, name: str, version: str, **extra) -> dict:
        _make_model_file(f"models/{name}/{version}/cls.onnx")
        payload = {
            "name": name,
            "version": version,
            "file_path": f"models/{name}/{version}/cls.onnx",
            "input_size": 224,
            "train_data_desc": "ChestX-ray14 train 74050 张",
            **extra,
        }
        resp = self.client.post("/api/v1/model-versions", json=payload, headers=self.admin_h)
        self.assertEqual(resp.status_code, 201, resp.text)
        return resp.json()

    # ---- 登记 ----

    def test_01_register_and_list(self) -> None:
        created = self._register("baseline", "0.1.0")
        self.assertFalse(created["is_active"])
        self.assertTrue(created["file_exists"])
        self.assertIsNotNone(created["file_size_mb"])

        resp = self.client.get("/api/v1/model-versions", headers=self.admin_h)
        self.assertEqual(resp.status_code, 200)
        names = {item["name"] for item in resp.json()}
        self.assertIn("baseline", names)

    def test_02_register_missing_file_rejected(self) -> None:
        resp = self.client.post("/api/v1/model-versions", json={
            "name": "ghost", "version": "0.1", "file_path": "models/ghost/none.onnx",
        }, headers=self.admin_h)
        self.assertEqual(resp.status_code, 422)
        self.assertIn("不存在", resp.json()["detail"])

    def test_03_register_path_escape_rejected(self) -> None:
        resp = self.client.post("/api/v1/model-versions", json={
            "name": "evil", "version": "0.1",
            "file_path": "../backend/app/core/config.py",
        }, headers=self.admin_h)
        self.assertEqual(resp.status_code, 400)
        self.assertIn("storage", resp.json()["detail"])

    def test_04_register_duplicate_rejected(self) -> None:
        self._register("baseline", "0.2.0")
        resp = self.client.post("/api/v1/model-versions", json={
            "name": "baseline", "version": "0.2.0", "file_path": "models/baseline/0.2.0/cls.onnx",
        }, headers=self.admin_h)
        self.assertEqual(resp.status_code, 409)

    def test_04b_label_order_mismatch_rejected(self) -> None:
        """训练侧标签顺序错位是灾难级错误（每维张冠李戴），登记时必须拦下。"""
        from app.core.labels import LABEL_CODES

        wrong = list(LABEL_CODES)
        wrong[0], wrong[1] = wrong[1], wrong[0]
        _make_model_file("models/swap/1.0/cls.onnx")
        resp = self.client.post("/api/v1/model-versions", json={
            "name": "swap", "version": "1.0",
            "file_path": "models/swap/1.0/cls.onnx",
            "label_codes": wrong,
        }, headers=self.admin_h)
        self.assertEqual(resp.status_code, 422)
        self.assertIn("顺序", resp.json()["detail"])

        # 顺序正确时通过
        resp = self.client.post("/api/v1/model-versions", json={
            "name": "swap", "version": "2.0",
            "file_path": "models/swap/1.0/cls.onnx",
            "label_codes": list(LABEL_CODES),
        }, headers=self.admin_h)
        self.assertEqual(resp.status_code, 201, resp.text)

    def test_05_upload_registers_version(self) -> None:
        resp = self.client.post(
            "/api/v1/model-versions/upload",
            files={"file": ("cls.onnx", b"\x00" * 2048, "application/octet-stream")},
            data={"name": "uploaded", "version": "0.1", "input_size": "224",
                  "metrics_json": json.dumps({"auc_macro": 0.83})},
            headers=self.admin_h,
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        body = resp.json()
        self.assertEqual(body["metrics"], {"auc_macro": 0.83})
        self.assertTrue(body["file_exists"])

    # ---- 启用与回退 ----

    def test_06_activate_is_globally_unique(self) -> None:
        v1 = self._register("unique", "1.0")
        v2 = self._register("unique", "2.0")

        resp = self.client.post(f"/api/v1/model-versions/{v1['id']}/activate", headers=self.admin_h)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["is_active"])

        resp = self.client.post(f"/api/v1/model-versions/{v2['id']}/activate", headers=self.admin_h)
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.json()["is_active"])

        with SessionLocal() as db:
            actives = db.query(ModelVersion).filter(ModelVersion.is_active.is_(True)).all()
            self.assertEqual(len(actives), 1, "全局同时只能有一个启用版本")
            self.assertEqual(actives[0].id, v2["id"])

    def test_07_rollback_switches_to_previous(self) -> None:
        v1 = self._register("rollback", "1.0")
        v2 = self._register("rollback", "2.0")
        self.client.post(f"/api/v1/model-versions/{v2['id']}/activate", headers=self.admin_h)

        resp = self.client.post(f"/api/v1/model-versions/{v2['id']}/rollback", headers=self.admin_h)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["id"], v1["id"], "应回退到最近的历史版本")

        with SessionLocal() as db:
            still_active = {
                v.id for v in db.query(ModelVersion).filter(ModelVersion.is_active.is_(True)).all()
            }
            self.assertEqual(still_active, {v1["id"]}, "回退后旧版本应被停用")

    # ---- 阈值 ----

    def test_08_threshold_defaults_and_update(self) -> None:
        version = self._register("thresholds", "1.0")
        resp = self.client.get(f"/api/v1/model-versions/{version['id']}/thresholds", headers=self.admin_h)
        self.assertEqual(resp.status_code, 200)
        items = {item["label_code"]: item for item in resp.json()}
        self.assertEqual(len(items), 14, "未配置的类别应给默认值 0.5")
        self.assertEqual(items["Hernia"]["threshold"], 0.5)

        resp = self.client.put(
            f"/api/v1/model-versions/{version['id']}/thresholds/Hernia",
            json={"threshold": 0.31},
            headers=self.admin_h,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(resp.json()["threshold"], 0.31)
        self.assertEqual(resp.json()["label_name"], "疝")

    def test_09_threshold_unknown_label_rejected(self) -> None:
        version = self._register("thresholds", "2.0")
        resp = self.client.put(
            f"/api/v1/model-versions/{version['id']}/thresholds/NotALabel",
            json={"threshold": 0.5},
            headers=self.admin_h,
        )
        self.assertEqual(resp.status_code, 400)

    def test_10_threshold_batch_all_or_nothing(self) -> None:
        version = self._register("thresholds", "3.0")
        resp = self.client.put(
            f"/api/v1/model-versions/{version['id']}/thresholds",
            json={"items": [
                {"label_code": "Mass", "threshold": 0.42},
                {"label_code": "Bad", "threshold": 0.1},
            ]},
            headers=self.admin_h,
        )
        self.assertEqual(resp.status_code, 400, "任一项非法时整组拒绝")

        resp = self.client.put(
            f"/api/v1/model-versions/{version['id']}/thresholds",
            json={"items": [
                {"label_code": "Mass", "threshold": 0.42},
                {"label_code": "Hernia", "threshold": 0.9},
            ]},
            headers=self.admin_h,
        )
        self.assertEqual(resp.status_code, 200)
        values = {item["label_code"]: item["threshold"] for item in resp.json()}
        self.assertEqual(values["Mass"], 0.42)
        self.assertEqual(values["Hernia"], 0.9)

    # ---- 权限与审计 ----

    def test_11_technician_cannot_manage(self) -> None:
        # technician 没有 model:manage / model:threshold
        resp = self.client.post("/api/v1/model-versions", json={
            "name": "x", "version": "1", "file_path": "models/x/1/cls.onnx",
        }, headers=self.tech_h)
        self.assertEqual(resp.status_code, 403)

    def test_12_audit_trail_records_actions(self) -> None:
        resp = self.client.get("/api/v1/audit-logs?action=model_activate&page_size=50", headers=self.admin_h)
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        items = body["items"] if isinstance(body, dict) else body
        actions = {item["action"] for item in items}
        self.assertTrue(actions & {"model_activate", "model_rollback", "model_import", "threshold_update"})

    def test_13_seed_mock_version_still_present(self) -> None:
        """种子里的 mock 版本不能被新接口挤掉：单 worker 任务用它兜底。"""
        with SessionLocal() as db:
            mock = db.query(ModelVersion).filter(ModelVersion.name == "mock-multitask").one_or_none()
            self.assertIsNotNone(mock)
            self.assertFalse(mock.is_active)


if __name__ == "__main__":
    unittest.main()
