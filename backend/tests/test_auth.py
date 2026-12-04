"""认证接口验证用例。

不依赖 pytest，直接标准库 unittest 运行：
    python -m unittest tests.test_auth -v

数据库与存储目录由 tests/__init__.py 统一指向独立位置，不污染开发库。
"""

from __future__ import annotations

import unittest

from tests import TEST_DB, TEST_STORAGE  # noqa: F401 导入即完成环境变量设置

from fastapi.testclient import TestClient  # noqa: E402

from app.db.init_db import init_db  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.user import User  # noqa: E402


class AuthTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        TEST_DB.unlink(missing_ok=True)
        init_db()
        cls.client = TestClient(app)

    @classmethod
    def tearDownClass(cls) -> None:
        from app.db.session import engine

        engine.dispose()

    # ---- 工具 ----
    def _login(self, username: str = "admin", password: str = "Admin@12345") -> dict:
        return self.client.post(
            "/api/v1/auth/login", json={"username": username, "password": password}
        )

    def _auth_header(self, token: str) -> dict:
        return {"Authorization": f"Bearer {token}"}

    # ---- 用例 ----
    def test_01_health(self) -> None:
        resp = self.client.get("/health")
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json()["status"], "ok")

    def test_02_login_success(self) -> None:
        resp = self._login()
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertIn("access_token", body)
        self.assertEqual(body["token_type"], "bearer")
        self.assertEqual(body["user"]["username"], "admin")
        self.assertTrue(body["expires_in"] > 0)

    def test_03_login_wrong_password(self) -> None:
        resp = self._login(password="wrong-password")
        self.assertEqual(resp.status_code, 401, resp.text)

    def test_04_login_unknown_user(self) -> None:
        """账号不存在与密码错误应返回同一提示，避免枚举用户名。"""
        resp = self._login(username="no_such_user")
        self.assertEqual(resp.status_code, 401)
        self.assertEqual(resp.json()["detail"], "用户名或密码错误")

    def test_05_me_requires_token(self) -> None:
        resp = self.client.get("/api/v1/auth/me")
        self.assertEqual(resp.status_code, 401, resp.text)

    def test_06_me_with_token(self) -> None:
        token = self._login().json()["access_token"]
        resp = self.client.get("/api/v1/auth/me", headers=self._auth_header(token))
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["username"], "admin")
        self.assertEqual([r["code"] for r in body["roles"]], ["admin"])
        # 管理员拥有全部 21 项权限
        self.assertEqual(len(body["permissions"]), 21, body["permissions"])
        self.assertIn("report:sign", body["permissions"])
        # 不得泄露密码字段
        self.assertNotIn("password", str(body))
        self.assertNotIn("password_hash", body)

    def test_07_invalid_token(self) -> None:
        resp = self.client.get("/api/v1/auth/me", headers=self._auth_header("not.a.jwt"))
        self.assertEqual(resp.status_code, 401)

    def test_08_form_login_for_swagger(self) -> None:
        resp = self.client.post(
            "/api/v1/auth/token",
            data={"username": "admin", "password": "Admin@12345"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertIn("access_token", resp.json())

    def test_09_disabled_user_cannot_login(self) -> None:
        with SessionLocal() as db:
            user = db.query(User).filter(User.username == "admin").one()
            user.is_active = False
            db.commit()
        try:
            resp = self._login()
            self.assertEqual(resp.status_code, 403, resp.text)
        finally:
            with SessionLocal() as db:
                user = db.query(User).filter(User.username == "admin").one()
                user.is_active = True
                db.commit()

    def test_10_change_password_flow(self) -> None:
        token = self._login().json()["access_token"]
        headers = self._auth_header(token)

        # 原密码错误应被拒绝
        bad = self.client.post(
            "/api/v1/auth/change-password",
            headers=headers,
            json={"old_password": "wrong", "new_password": "NewPass@2026"},
        )
        self.assertEqual(bad.status_code, 400, bad.text)

        # 新旧相同应被拒绝
        same = self.client.post(
            "/api/v1/auth/change-password",
            headers=headers,
            json={"old_password": "Admin@12345", "new_password": "Admin@12345"},
        )
        self.assertEqual(same.status_code, 400, same.text)

        # 正常修改
        ok = self.client.post(
            "/api/v1/auth/change-password",
            headers=headers,
            json={"old_password": "Admin@12345", "new_password": "NewPass@2026"},
        )
        self.assertEqual(ok.status_code, 200, ok.text)

        # 旧密码失效、新密码可用
        self.assertEqual(self._login().status_code, 401)
        self.assertEqual(self._login(password="NewPass@2026").status_code, 200)

        # 还原，保证用例可重复执行
        token2 = self._login(password="NewPass@2026").json()["access_token"]
        back = self.client.post(
            "/api/v1/auth/change-password",
            headers=self._auth_header(token2),
            json={"old_password": "NewPass@2026", "new_password": "Admin@12345"},
        )
        self.assertEqual(back.status_code, 200, back.text)

    def test_11_login_writes_audit_log(self) -> None:
        from app.models.audit import AuditLog

        self._login()
        with SessionLocal() as db:
            count = db.query(AuditLog).filter(AuditLog.action == "login").count()
        self.assertGreaterEqual(count, 1)

    def test_12_password_not_stored_in_plaintext(self) -> None:
        with SessionLocal() as db:
            user = db.query(User).filter(User.username == "admin").one()
            self.assertTrue(user.password_hash.startswith("pbkdf2_sha256$"))
            self.assertNotIn("Admin@12345", user.password_hash)


if __name__ == "__main__":
    unittest.main(verbosity=2)
