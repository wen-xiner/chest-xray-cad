"""诊断报告模块验证用例。

运行：
    python -m unittest tests.test_reports -v

覆盖：从分析结果生成草稿、编辑、提交、双签拦截、驳回返工、
签发、PDF 导出、状态机与权限约束、流转日志完整性。
"""

from __future__ import annotations

import shutil
import time
import unittest

from tests import SAMPLE_DIR, TEST_DB, TEST_STORAGE

from fastapi.testclient import TestClient  # noqa: E402

from app.core.security import hash_password  # noqa: E402
from app.db.init_db import init_db  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.main import app  # noqa: E402
from app.models.report import Report  # noqa: E402
from app.models.user import Role, User  # noqa: E402
from tests.fixtures import make_test_dicom  # noqa: E402

ADMIN = {"username": "admin", "password": "Admin@12345"}
DOC = {"username": "doc_wang", "password": "Doc@12345"}
REV = {"username": "rev_li", "password": "Rev@12345"}
TECH = {"username": "tech_zhao", "password": "Tech@12345"}


class ReportModuleTestCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        TEST_DB.unlink(missing_ok=True)
        shutil.rmtree(TEST_STORAGE, ignore_errors=True)
        TEST_STORAGE.mkdir(parents=True, exist_ok=True)
        init_db()

        cls.client = TestClient(app)
        cls._seed_accounts()

        cls.admin_h = cls._auth(ADMIN)
        cls.doc_h = cls._auth(DOC)
        cls.rev_h = cls._auth(REV)
        cls.tech_h = cls._auth(TECH)

        cls.image_ids = cls._prepare_images()

    @classmethod
    def tearDownClass(cls) -> None:
        from app.db.session import engine

        engine.dispose()

    # ---- 初始化 ----
    @classmethod
    def _auth(cls, cred: dict) -> dict:
        resp = cls.client.post("/api/v1/auth/login", json=cred)
        assert resp.status_code == 200, f"账号 {cred['username']} 登录失败：{resp.text}"
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    @classmethod
    def _seed_accounts(cls) -> None:
        """建三个角色账号：诊断医师、审核医师、技师。"""
        mapping = [
            ("doc_wang", "Doc@12345", "王医生", "radiologist"),
            ("rev_li", "Rev@12345", "李主任", "auditor"),
            ("tech_zhao", "Tech@12345", "赵技师", "technician"),
        ]
        with SessionLocal() as db:
            for username, pwd, real_name, role_code in mapping:
                if db.query(User).filter(User.username == username).first():
                    continue
                role = db.query(Role).filter(Role.code == role_code).one()
                user = User(
                    username=username,
                    password_hash=hash_password(pwd),
                    real_name=real_name,
                    is_active=True,
                )
                user.roles = [role]
                db.add(user)
            db.commit()

    @classmethod
    def _prepare_images(cls) -> list[int]:
        """上传两张影像：一张跑过分析，一张没有分析结果。"""
        ids = []
        for name, patient, accession in [
            ("rp_01.dcm", "RP001", "RPA001"),
            ("rp_02.dcm", "RP002", "RPA002"),
        ]:
            path = make_test_dicom(
                SAMPLE_DIR / name, patient_id=patient, accession_no=accession, study_date="20260301"
            )
            with open(path, "rb") as fh:
                resp = cls.client.post(
                    "/api/v1/images/upload",
                    files={"file": (path.name, fh, "application/octet-stream")},
                    headers=cls.admin_h,
                )
            assert resp.status_code == 201, resp.text
            ids.append(resp.json()["image"]["id"])

        # 只给第一张跑分析。阈值取 0.02：mock 的概率分布较平，
        # 阈值过高可能一类都不过线，导致"有阳性"相关断言偶发失败
        task = cls.client.post(
            "/api/v1/analyses",
            json={"image_ids": [ids[0]], "threshold": 0.02},
            headers=cls.admin_h,
        ).json()
        deadline = time.time() + 20
        while time.time() < deadline:
            detail = cls.client.get(
                f"/api/v1/analyses/{task['id']}", headers=cls.admin_h
            ).json()
            if detail["status"] in {"success", "failed", "canceled"}:
                assert detail["status"] == "success", detail.get("error_message")
                break
            time.sleep(0.05)
        return ids

    # ---- 工具 ----
    def _create(self, image_id: int, headers: dict | None = None, **extra):
        payload = {"image_id": image_id}
        payload.update(extra)
        return self.client.post("/api/v1/reports", json=payload, headers=headers or self.doc_h)

    def _new_report(self, image_id: int) -> dict:
        """建一份新草稿；若该影像已有未签发报告则先清理，保证用例可重复。"""
        with SessionLocal() as db:
            for report in (
                db.query(Report)
                .filter(Report.image_id == image_id, Report.status != "signed")
                .all()
            ):
                db.delete(report)
            db.commit()
        resp = self._create(image_id)
        self.assertEqual(resp.status_code, 201, resp.text)
        return resp.json()

    # ---- 用例 ----
    def test_01_create_draft_from_analysis(self) -> None:
        report = self._new_report(self.image_ids[0])

        self.assertEqual(report["status"], "draft")
        self.assertEqual(report["status_label"], "草稿")
        self.assertTrue(report["is_ai_draft"], "有分析结果时应标记为 AI 草稿")
        self.assertEqual(report["author_name"], "王医生")
        self.assertTrue(report["report_no"].startswith("RPT-"))

        # 病灶提示应来自模型输出，影像所见不应与阳性结论矛盾
        self.assertIn("计算机辅助分析提示", report["impression"])
        self.assertIn("置信度", report["impression"])
        self.assertIn("仅供阅片参考", report["impression"])
        self.assertNotIn("透亮度正常", report["findings"], "有阳性时不应给正常描述模板")
        self.assertTrue(report["suggestion"])

    def test_02_duplicate_draft_rejected(self) -> None:
        self._new_report(self.image_ids[0])
        resp = self._create(self.image_ids[0])
        self.assertEqual(resp.status_code, 409, resp.text)
        self.assertIn("已有未签发报告", resp.json()["detail"])

    def test_03_create_without_analysis_uses_normal_template(self) -> None:
        report = self._new_report(self.image_ids[1])
        self.assertFalse(report["is_ai_draft"], "无分析结果时不应标记为 AI 草稿")
        self.assertIn("透亮度正常", report["findings"])
        self.assertIn("未见明确异常", report["impression"])
        self.assertIn("随访", report["suggestion"])

    def test_04_edit_draft(self) -> None:
        report = self._new_report(self.image_ids[0])
        resp = self.client.put(
            f"/api/v1/reports/{report['id']}",
            headers=self.doc_h,
            json={"findings": "右下肺野可见片状高密度影，边界不清。"},
        )
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertEqual(resp.json()["findings"], "右下肺野可见片状高密度影，边界不清。")
        # 未传的字段保持不变
        self.assertEqual(resp.json()["impression"], report["impression"])

    def test_05_submit_requires_content(self) -> None:
        report = self._new_report(self.image_ids[0])
        self.client.put(
            f"/api/v1/reports/{report['id']}", headers=self.doc_h, json={"findings": "   "}
        )
        resp = self.client.post(f"/api/v1/reports/{report['id']}/submit", headers=self.doc_h)
        self.assertEqual(resp.status_code, 400, resp.text)
        self.assertIn("不能为空", resp.json()["detail"])

    def test_06_full_flow_with_double_sign(self) -> None:
        report = self._new_report(self.image_ids[0])
        rid = report["id"]

        # 1) 提交
        submitted = self.client.post(f"/api/v1/reports/{rid}/submit", headers=self.doc_h)
        self.assertEqual(submitted.status_code, 200, submitted.text)
        self.assertEqual(submitted.json()["status"], "pending")
        self.assertEqual(submitted.json()["version"], report["version"] + 1)

        # 2) 诊断医师没有签发权限，先被权限层拦下
        self_sign = self.client.post(f"/api/v1/reports/{rid}/sign", headers=self.doc_h)
        self.assertEqual(self_sign.status_code, 403, self_sign.text)
        self.assertIn("缺少权限", self_sign.json()["detail"])

        # 3) 审核医师驳回
        rejected = self.client.post(
            f"/api/v1/reports/{rid}/reject",
            headers=self.rev_h,
            json={"comment": "影像所见描述过简，请补充病灶边界与周围结构关系。"},
        )
        self.assertEqual(rejected.status_code, 200, rejected.text)
        self.assertEqual(rejected.json()["status"], "rejected")
        self.assertIn("过简", rejected.json()["review_comment"])
        self.assertEqual(rejected.json()["reviewer_name"], "李主任")

        # 4) 驳回后编辑，状态自动回到草稿
        edited = self.client.put(
            f"/api/v1/reports/{rid}",
            headers=self.doc_h,
            json={"findings": "右下肺野可见片状高密度影，边界模糊，邻近胸膜增厚。"},
        )
        self.assertEqual(edited.status_code, 200, edited.text)
        self.assertEqual(edited.json()["status"], "draft", "驳回后修改应自动回到草稿态")

        # 5) 重新提交并签发
        self.assertEqual(
            self.client.post(f"/api/v1/reports/{rid}/submit", headers=self.doc_h).status_code, 200
        )
        signed = self.client.post(f"/api/v1/reports/{rid}/sign", headers=self.rev_h)
        self.assertEqual(signed.status_code, 200, signed.text)
        self.assertEqual(signed.json()["status"], "signed")
        self.assertEqual(signed.json()["status_label"], "已签发")
        self.assertIsNotNone(signed.json()["signed_at"])

    def test_07_signed_report_is_locked(self) -> None:
        report = self._new_report(self.image_ids[0])
        rid = report["id"]
        self.client.post(f"/api/v1/reports/{rid}/submit", headers=self.doc_h)
        self.client.post(f"/api/v1/reports/{rid}/sign", headers=self.rev_h)

        edit = self.client.put(
            f"/api/v1/reports/{rid}", headers=self.doc_h, json={"findings": "再改一次"}
        )
        self.assertEqual(edit.status_code, 400, edit.text)
        self.assertIn("不可编辑", edit.json()["detail"])

        again = self.client.post(f"/api/v1/reports/{rid}/submit", headers=self.doc_h)
        self.assertEqual(again.status_code, 400)

    def test_08_reject_requires_pending(self) -> None:
        report = self._new_report(self.image_ids[0])
        resp = self.client.post(
            f"/api/v1/reports/{report['id']}/reject",
            headers=self.rev_h,
            json={"comment": "草稿还没提交，无法驳回"},
        )
        self.assertEqual(resp.status_code, 400, resp.text)

        # 驳回意见必填
        self.client.post(f"/api/v1/reports/{report['id']}/submit", headers=self.doc_h)
        empty = self.client.post(
            f"/api/v1/reports/{report['id']}/reject", headers=self.rev_h, json={"comment": ""}
        )
        self.assertEqual(empty.status_code, 422, empty.text)

    def test_09_pdf_export(self) -> None:
        report = self._new_report(self.image_ids[0])
        rid = report["id"]

        draft_pdf = self.client.get(f"/api/v1/reports/{rid}/pdf", headers=self.doc_h)
        self.assertEqual(draft_pdf.status_code, 200, draft_pdf.text)
        self.assertEqual(draft_pdf.headers["content-type"], "application/pdf")
        self.assertTrue(draft_pdf.content.startswith(b"%PDF"), "应是合法 PDF")
        self.assertGreater(len(draft_pdf.content), 2000)
        # 草稿导出不登记归档
        self.assertIsNone(
            self.client.get(f"/api/v1/reports/{rid}", headers=self.doc_h).json()["pdf_url"]
        )

        # 签发后再导出，应登记 pdf_url 并写日志
        self.client.post(f"/api/v1/reports/{rid}/submit", headers=self.doc_h)
        self.client.post(f"/api/v1/reports/{rid}/sign", headers=self.rev_h)
        self.client.get(f"/api/v1/reports/{rid}/pdf", headers=self.rev_h)

        detail = self.client.get(f"/api/v1/reports/{rid}", headers=self.doc_h).json()
        self.assertIsNotNone(detail["pdf_url"])
        actions = [log["action"] for log in detail["logs"]]
        self.assertIn("export", actions)

        stored = TEST_STORAGE / "reports" / f"{report['report_no']}.pdf"
        self.assertTrue(stored.exists(), "PDF 应落盘归档")

    def test_10_flow_logs_complete(self) -> None:
        report = self._new_report(self.image_ids[0])
        rid = report["id"]
        self.client.post(f"/api/v1/reports/{rid}/submit", headers=self.doc_h)
        self.client.post(
            f"/api/v1/reports/{rid}/reject", headers=self.rev_h, json={"comment": "请补充"}
        )
        self.client.put(
            f"/api/v1/reports/{rid}", headers=self.doc_h, json={"findings": "补充后所见"}
        )

        detail = self.client.get(f"/api/v1/reports/{rid}", headers=self.doc_h).json()
        actions = [log["action"] for log in detail["logs"]]
        self.assertEqual(actions, ["create", "submit", "reject", "edit"])
        for log in detail["logs"]:
            self.assertIsNotNone(log["operator_id"])
            self.assertIsNotNone(log["created_at"])

        # 状态流转要记全
        transitions = [(log["from_status"], log["to_status"]) for log in detail["logs"]]
        self.assertIn(("draft", "pending"), transitions)
        self.assertIn(("pending", "rejected"), transitions)
        self.assertIn(("rejected", "draft"), transitions)

    def test_11_list_and_filters(self) -> None:
        resp = self.client.get("/api/v1/reports", headers=self.doc_h)
        self.assertEqual(resp.status_code, 200, resp.text)
        self.assertGreaterEqual(resp.json()["total"], 1)

        filtered = self.client.get(
            "/api/v1/reports", headers=self.doc_h, params={"status": "signed"}
        ).json()
        self.assertTrue(all(item["status"] == "signed" for item in filtered["items"]))

        by_patient = self.client.get(
            "/api/v1/reports", headers=self.doc_h, params={"patient_no": "RP001"}
        ).json()
        self.assertGreaterEqual(by_patient["total"], 1)

        by_author = self.client.get(
            "/api/v1/reports", headers=self.doc_h, params={"author_id": 2}
        )
        self.assertEqual(by_author.status_code, 200, by_author.text)
        self.assertIsInstance(by_author.json()["items"], list)

    def test_12_permission_matrix(self) -> None:
        report = self._new_report(self.image_ids[0])
        rid = report["id"]

        # 技师没有建报告权限
        create = self._create(self.image_ids[1], headers=self.tech_h)
        self.assertEqual(create.status_code, 403, create.text)

        # 技师不能签发
        self.client.post(f"/api/v1/reports/{rid}/submit", headers=self.doc_h)
        sign = self.client.post(f"/api/v1/reports/{rid}/sign", headers=self.tech_h)
        self.assertEqual(sign.status_code, 403, sign.text)

        # 诊断医师没有 report:sign 权限
        doc_sign = self.client.post(f"/api/v1/reports/{rid}/sign", headers=self.doc_h)
        self.assertEqual(doc_sign.status_code, 403, doc_sign.text)

        # 审核医师可以驳回
        reject = self.client.post(
            f"/api/v1/reports/{rid}/reject", headers=self.rev_h, json={"comment": "需要修改"}
        )
        self.assertEqual(reject.status_code, 200, reject.text)

    def test_13_unauthenticated(self) -> None:
        self.assertEqual(self.client.get("/api/v1/reports").status_code, 401)

    def test_14_not_found(self) -> None:
        self.assertEqual(
            self.client.get("/api/v1/reports/999999", headers=self.doc_h).status_code, 404
        )

    def test_15_result_mismatch_rejected(self) -> None:
        """指定不属于该影像的分析结果应被拒。"""
        with SessionLocal() as db:
            from app.models.analysis import AnalysisResult

            other = (
                db.query(AnalysisResult)
                .filter(AnalysisResult.image_id == self.image_ids[0])
                .first()
            )
        if other is None:
            self.skipTest("没有可用的分析结果")

        with SessionLocal() as db:
            for report in (
                db.query(Report)
                .filter(Report.image_id == self.image_ids[1], Report.status != "signed")
                .all()
            ):
                db.delete(report)
            db.commit()

        resp = self._create(self.image_ids[1], result_id=other.id)
        self.assertEqual(resp.status_code, 400, resp.text)
        self.assertIn("不匹配", resp.json()["detail"])

    def test_16_double_sign_enforced(self) -> None:
        """管理员拥有全部权限，正好用来验证双签规则本身。

        诊断医师没有 report:sign，会被权限层先拦住，
        只有"既有签发权又是作者本人"才能触发双签校验。
        """
        with SessionLocal() as db:
            for report in (
                db.query(Report)
                .filter(Report.image_id == self.image_ids[1], Report.status != "signed")
                .all()
            ):
                db.delete(report)
            db.commit()

        report = self._create(self.image_ids[1], headers=self.admin_h).json()
        rid = report["id"]
        self.assertEqual(report["author_name"], "系统管理员")

        self.client.post(f"/api/v1/reports/{rid}/submit", headers=self.admin_h)
        self_sign = self.client.post(f"/api/v1/reports/{rid}/sign", headers=self.admin_h)
        self.assertEqual(self_sign.status_code, 403, self_sign.text)
        self.assertIn("双签", self_sign.json()["detail"])

        # 换成其他审核医师即可签发
        ok = self.client.post(f"/api/v1/reports/{rid}/sign", headers=self.rev_h)
        self.assertEqual(ok.status_code, 200, ok.text)
        self.assertEqual(ok.json()["status"], "signed")
        self.assertEqual(ok.json()["reviewer_name"], "李主任")


if __name__ == "__main__":
    unittest.main(verbosity=2)
