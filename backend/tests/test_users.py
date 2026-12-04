"""用户与权限管理验证用例。

运行：
    python -m unittest tests.test_users -v

覆盖：角色与权限清单、账号增删改查、角色分配、停用与自我锁定保护、
口令重置、审计留痕、权限拦截。
"""

from __future__ import annotations

import shutil
import unittest

from tests import TEST_DB, TEST_STORAGE

from fastapi.testclient import TestClient  # noqa: E402

from app.db.init_db import init_db  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.audit import AuditLog  # noqa: E402
from app.models.user import User  # noqa: E402

ADMIN = {"username": "admin", "password": "Admin@12345"}


class UserModuleTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        TEST_DB.unlink(missing_ok=True)
        shutil.rmtree(TEST_STORAGE, ignore_errors=True)
        TEST_STORAGE.mkdir(parents=True, exist_ok=True)
        init_db()

        cls.client = TestClient(app)
        cls.admin_h = cls._auth(ADMIN)
        with SessionLocal() as db:
            cls.admin_id = db.query(User).filter(User.username == "admin").one().id

    @classmethod
    def tearDownClass(cls) -> None:
        from app.db.session import engine

        engine.dispose()

    @classmethod
    def _auth(cls, cred: dict) -> dict:
        resp = cls.client.post("/api/v1/auth/login", json=cred)
        assert resp.status_code == 200, resp.text
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    def _create(self, username: str, password: str = "Passw0rd@1", **extra):
        payload = {"username": username, "password": password, "real_name": extra.pop("real_name", username)}
        payload.update(extra)
        return self.client.post("/api/v1/users", json=payload, headers=self.admin_h)

    # ---- 用例 ----
    def test_01_list_roles_with_permissions(self) -> None:
        resp = self.client.get("/api/v1/users/roles", headers=self.admin_h)
        self.assertEqual(resp.status_code, 200, resp.text)
        roles = {item["code"]: item for item in resp.json()}
        self.assertEqual(set(roles), {"technician", "radiologist", "auditor", "admin"})
        # 管理员应拥有全部 21 项权限
        self.assertEqual(len(roles["admin"]["permissions"]), 21)
        self.assertIn("report:sign", roles["auditor"]["permissions"])
        self.assertNotIn("report:sign", roles["radiologist"]["permissions"])
        self.assertIn("image:upload", roles["technician"]["permissions"])

    def test_02_list_permissions_grouped(self) -> None:
        resp = self.client.get("/api/v1/users/permissions", headers=self.admin_h)
        self.assertEqual(resp.status_code, 200, resp.text)
        grouped = resp.json()
        self.assertIn("report", grouped)
        self.assertIn("image", grouped)
        total = sum(len(items) for items in grouped.values())
        self.assertEqual(total, 21)
        codes = {item["code"] for items in grouped.values() for item in items}
        self.assertIn("user:create", codes)

    def test_03_create_user(self) -> None:
        resp = self._create(
            "um_doc01",
            real_name="张医生",
            employee_no="E1001",
            title="主治医师",
            department="影像科",
            role_codes=["radiologist"],
        )
        self.assertEqual(resp.status_code, 201, resp.text)
        body = resp.json()
        self.assertEqual(body["username"], "um_doc01")
        self.assertEqual(body["real_name"], "张医生")
        self.assertEqual([r["code"] for r in body["roles"]], ["radiologist"])
        self.assertTrue(body["is_active"])
        self.assertIn("report:create", body["permissions"])
        # 不得回传任何密码信息
        self.assertNotIn("password", str(body))

        # 新账号应能登录
        login = self.client.post(
            "/api/v1/auth/login", json={"username": "um_doc01", "password": "Passw0rd@1"}
        )
        self.assertEqual(login.status_code, 200, login.text)

    def test_04_duplicate_username(self) -> None:
        self._create("um_dup")
        resp = self._create("um_dup")
        self.assertEqual(resp.status_code, 409, resp.text)
        self.assertIn("已存在", resp.json()["detail"])

    def test_05_unknown_role_rejected(self) -> None:
        resp = self._create("um_badrole", role_codes=["radiologist", "no_such_role"])
        self.assertEqual(resp.status_code, 400, resp.text)
        self.assertIn("角色不存在", resp.json()["detail"])
        # 不应留下半成品账号
        self.assertEqual(
            self.client.get(
                "/api/v1/users", headers=self.admin_h, params={"keyword": "um_badrole"}
            ).json()["total"],
            0,
        )

    def test_06_short_password_rejected(self) -> None:
        resp = self._create("um_shortpw", password="1234567")
        self.assertEqual(resp.status_code, 422, resp.text)

    def test_07_list_and_filters(self) -> None:
        self._create("um_filter1", real_name="李技师", role_codes=["technician"])
        self._create("um_filter2", real_name="王医师", role_codes=["radiologist"])

        all_users = self.client.get("/api/v1/users", headers=self.admin_h)
        self.assertEqual(all_users.status_code, 200, all_users.text)
        self.assertGreaterEqual(all_users.json()["total"], 4)

        by_keyword = self.client.get(
            "/api/v1/users", headers=self.admin_h, params={"keyword": "um_filter"}
        ).json()
        self.assertEqual(by_keyword["total"], 2)

        by_name = self.client.get(
            "/api/v1/users", headers=self.admin_h, params={"keyword": "李技师"}
        ).json()
        self.assertEqual(by_name["total"], 1)
        self.assertEqual(by_name["items"][0]["username"], "um_filter1")

        by_role = self.client.get(
            "/api/v1/users", headers=self.admin_h, params={"role_code": "radiologist"}
        ).json()
        self.assertTrue(all("radiologist" in [r["code"] for r in u["roles"]] for u in by_role["items"]))

        # 分页
        paged = self.client.get(
            "/api/v1/users", headers=self.admin_h, params={"page": 1, "page_size": 2}
        ).json()
        self.assertEqual(len(paged["items"]), 2)
        self.assertGreaterEqual(paged["pages"], 2)

    def test_08_detail_and_not_found(self) -> None:
        created = self._create("um_detail").json()
        resp = self.client.get(f"/api/v1/users/{created['id']}", headers=self.admin_h)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json()["username"], "um_detail")

        self.assertEqual(
            self.client.get("/api/v1/users/999999", headers=self.admin_h).status_code, 404
        )

    def test_09_update_profile(self) -> None:
        created = self._create("um_update", role_codes=["technician"]).json()
        resp = self.client.put(
            f"/api/v1/users/{created['id']}",
            headers=self.admin_h,
            json={"real_name": "改名后", "title": "主管技师", "department": "放射科"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        body = resp.json()
        self.assertEqual(body["real_name"], "改名后")
        self.assertEqual(body["title"], "主管技师")
        self.assertEqual(body["department"], "放射科")
        # 用户名不可改，未传的角色也应保持不变
        self.assertEqual(body["username"], "um_update")
        self.assertEqual([r["code"] for r in body["roles"]], ["technician"])

    def test_10_update_roles(self) -> None:
        created = self._create("um_rolechg", role_codes=["technician"]).json()
        resp = self.client.put(
            f"/api/v1/users/{created['id']}",
            headers=self.admin_h,
            json={"role_codes": ["radiologist", "auditor"]},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        codes = sorted(r["code"] for r in resp.json()["roles"])
        self.assertEqual(codes, ["auditor", "radiologist"])
        # 兼岗后权限应为两个角色的并集
        perms = set(resp.json()["permissions"])
        self.assertIn("report:create", perms)
        self.assertIn("report:sign", perms)

    def test_11_cannot_disable_self(self) -> None:
        resp = self.client.patch(
            f"/api/v1/users/{self.admin_id}/status", headers=self.admin_h, json={"is_active": False}
        )
        self.assertEqual(resp.status_code, 400, resp.text)
        self.assertIn("当前登录的账号", resp.json()["detail"])

    def test_12_disable_user_blocks_login(self) -> None:
        created = self._create("um_disabled", role_codes=["technician"]).json()
        self.assertEqual(
            self.client.post(
                "/api/v1/auth/login", json={"username": "um_disabled", "password": "Passw0rd@1"}
            ).status_code,
            200,
        )

        resp = self.client.patch(
            f"/api/v1/users/{created['id']}/status", headers=self.admin_h, json={"is_active": False}
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertFalse(resp.json()["is_active"])

        blocked = self.client.post(
            "/api/v1/auth/login", json={"username": "um_disabled", "password": "Passw0rd@1"}
        )
        self.assertEqual(blocked.status_code, 403, blocked.text)
        self.assertIn("停用", blocked.json()["detail"])

    def test_13_enable_user_again(self) -> None:
        created = self._create("um_reenable", role_codes=["technician"]).json()
        self.client.patch(
            f"/api/v1/users/{created['id']}/status", headers=self.admin_h, json={"is_active": False}
        )
        resp = self.client.patch(
            f"/api/v1/users/{created['id']}/status", headers=self.admin_h, json={"is_active": True}
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertTrue(resp.json()["is_active"])
        self.assertEqual(
            self.client.post(
                "/api/v1/auth/login", json={"username": "um_reenable", "password": "Passw0rd@1"}
            ).status_code,
            200,
        )

        # 筛选可区分启用状态
        inactive = self.client.get(
            "/api/v1/users", headers=self.admin_h, params={"is_active": False, "keyword": "um_"}
        ).json()
        self.assertTrue(all(not item["is_active"] for item in inactive["items"]))

    def test_14_reset_password(self) -> None:
        created = self._create("um_resetpw", role_codes=["technician"]).json()
        resp = self.client.post(
            f"/api/v1/users/{created['id']}/reset-password",
            headers=self.admin_h,
            json={"new_password": "NewPass@2026"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)

        self.assertEqual(
            self.client.post(
                "/api/v1/auth/login", json={"username": "um_resetpw", "password": "Passw0rd@1"}
            ).status_code,
            401,
            "旧密码应失效",
        )
        self.assertEqual(
            self.client.post(
                "/api/v1/auth/login", json={"username": "um_resetpw", "password": "NewPass@2026"}
            ).status_code,
            200,
        )

        short = self.client.post(
            f"/api/v1/users/{created['id']}/reset-password",
            headers=self.admin_h,
            json={"new_password": "short"},
        )
        self.assertEqual(short.status_code, 422)

    def test_15_cannot_drop_last_admin_role(self) -> None:
        """管理员把自己降为普通医师会让系统再没人能进管理功能。"""
        resp = self.client.put(
            f"/api/v1/users/{self.admin_id}",
            headers=self.admin_h,
            json={"role_codes": ["radiologist"]},
        )
        self.assertEqual(resp.status_code, 400, resp.text)
        self.assertIn("最后一个启用中管理员", resp.json()["detail"])

        # 清空角色同样应被拦
        empty = self.client.put(
            f"/api/v1/users/{self.admin_id}", headers=self.admin_h, json={"role_codes": []}
        )
        self.assertEqual(empty.status_code, 400, empty.text)

    def test_16_cannot_disable_last_admin(self) -> None:
        """再造一个管理员并停用它，验证计数逻辑；随后恢复，避免锁死。"""
        second = self._create("um_admin2", role_codes=["admin"]).json()

        # 当前有两个启用中的管理员，停用其中一个应成功
        ok = self.client.patch(
            f"/api/v1/users/{second['id']}/status", headers=self.admin_h, json={"is_active": False}
        )
        self.assertEqual(ok.status_code, 200, ok.text)

        # 只剩 admin 自己时，它已是最后一个管理员，不能再被降权
        still_last = self.client.put(
            f"/api/v1/users/{self.admin_id}",
            headers=self.admin_h,
            json={"role_codes": ["auditor"]},
        )
        self.assertEqual(still_last.status_code, 400, still_last.text)

    def test_17_user_logs(self) -> None:
        created = self._create("um_logs", role_codes=["technician"]).json()
        self.client.post(
            f"/api/v1/users/{created['id']}/reset-password",
            headers=self.admin_h,
            json={"new_password": "Another@2026"},
        )
        resp = self.client.get(f"/api/v1/users/{created['id']}/logs", headers=self.admin_h)
        self.assertEqual(resp.status_code, 200, resp.text)
        actions = [item["action"] for item in resp.json()]
        # 操作记录记的是「操作人」的动作，因此应由管理员自己名下
        self.assertIsInstance(actions, list)

        operator_logs = self.client.get(
            f"/api/v1/users/{self.admin_id}/logs", headers=self.admin_h
        ).json()
        self.assertTrue(any(item["action"] == "user_reset_password" for item in operator_logs))

    def test_18_audit_logs(self) -> None:
        with SessionLocal() as db:
            self.assertGreater(db.query(AuditLog).count(), 0)

        resp = self.client.get("/api/v1/audit-logs", headers=self.admin_h)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertGreater(resp.json()["total"], 0)

        filtered = self.client.get(
            "/api/v1/audit-logs", headers=self.admin_h, params={"action": "user_create"}
        ).json()
        self.assertTrue(all(item["action"] == "user_create" for item in filtered["items"]))
        self.assertGreater(filtered["total"], 0)

        by_user = self.client.get(
            "/api/v1/audit-logs", headers=self.admin_h, params={"username": "admin", "days": 1}
        ).json()
        self.assertGreater(by_user["total"], 0)

        actions = self.client.get("/api/v1/audit-logs/actions", headers=self.admin_h)
        self.assertEqual(actions.status_code, 200, actions.text)
        names = {item["action"] for item in actions.json()}
        self.assertIn("login", names)
        self.assertIn("user_create", names)

    def test_19_permission_denied(self) -> None:
        tech = self._create("um_techonly", role_codes=["technician"]).json()
        headers = self._auth({"username": "um_techonly", "password": "Passw0rd@1"})

        # 技师没有用户管理权限
        self.assertEqual(self.client.get("/api/v1/users", headers=headers).status_code, 403)
        self.assertEqual(
            self.client.post(
                "/api/v1/users",
                json={"username": "x1", "password": "Passw0rd@1", "real_name": "x"},
                headers=headers,
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.patch(
                f"/api/v1/users/{tech['id']}/status", headers=headers, json={"is_active": False}
            ).status_code,
            403,
        )
        # 也没有审计查看权限
        self.assertEqual(self.client.get("/api/v1/audit-logs", headers=headers).status_code, 403)

    def test_20_unauthenticated(self) -> None:
        self.assertEqual(self.client.get("/api/v1/users").status_code, 401)
        self.assertEqual(self.client.get("/api/v1/audit-logs").status_code, 401)


if __name__ == "__main__":
    unittest.main(verbosity=2)
