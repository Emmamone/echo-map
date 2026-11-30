# -*- coding: utf-8 -*-
"""投稿 → 登录 → 审核 → 发布 的端到端测试（标准库 unittest）。

运行：
  cd demo
  python -m unittest discover -s tests -v
"""

import os
import re
import shutil
import sys
import tempfile
import unittest

BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, BASE_DIR)

_TEST_DATA_DIR = tempfile.mkdtemp(prefix="xinji-test-")
os.environ.update(
    {
        "DATA_DIR": _TEST_DATA_DIR,
        "SECRET_KEY": "unit-test-secret-key",
        "ADMIN_USERNAME": "admin",
        "ADMIN_PASSWORD": "test-password-123",
        "ADMIN_SESSION_HOURS": "2",
        "SUBMISSIONS_PER_HOUR": "1000",
        "SMTP_HOST": "",
        "NOTIFY_EMAIL": "",
        "SITE_BASE_URL": "",
        "FLASK_DEBUG": "0",
    }
)

import app as app_module  # noqa: E402
from data import submissions as store  # noqa: E402

CSRF_RE = re.compile(r'name="csrf_token" value="([^"]+)"')
LONG_SUMMARY = "元丰二年，他因诗文被劾入狱，后谪居黄州。这段经历让他重新思考人生，也留下了许多重要的作品。"


class SubmissionFlowTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        app_module.app.config.update(TESTING=True, WTF_CSRF_ENABLED=False)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(_TEST_DATA_DIR, ignore_errors=True)

    def setUp(self):
        store._clear_all_for_tests()
        app_module.LOGIN_LIMITER.reset("127.0.0.1")
        app_module.config.SUBMISSIONS_PER_HOUR = 1000
        self.client = app_module.app.test_client()

    # ---------- helpers ----------
    def csrf(self, path):
        response = self.client.get(path)
        self.assertEqual(response.status_code, 200, path)
        match = CSRF_RE.search(response.get_data(as_text=True))
        self.assertIsNotNone(match, f"页面没有 CSRF token：{path}")
        return match.group(1)

    def login(self, password="test-password-123", username="admin", next_url=""):
        token = self.csrf("/admin/login")
        return self.client.post(
            "/admin/login",
            data={"username": username, "password": password, "csrf_token": token, "next": next_url},
            follow_redirects=False,
        )

    def submission_data(self, **overrides):
        data = {
            "csrf_token": self.csrf("/contribute"),
            "person_name": "苏轼",
            "event_title": "乌台诗案后谪居黄州",
            "event_time": "1082 年",
            "location": "黄州（今湖北黄冈）",
            "summary": LONG_SUMMARY,
            "source": "《宋史·苏轼传》",
            "contributor_name": "测试同学",
            "contributor_contact": "test@example.com",
            "consent": "1",
        }
        data.update(overrides)
        return data

    def admin_data(self, **overrides):
        data = {
            "person_name": "苏轼",
            "event_title": "乌台诗案后谪居黄州",
            "event_time": "1082 年",
            "location": "黄州（今湖北黄冈）",
            "summary": LONG_SUMMARY,
            "source": "《宋史·苏轼传》",
            "historical_sources": "已核对《宋史》卷三三八。",
            "latitude": "30.45",
            "longitude": "114.87",
            "admin_notes": "可制作独白。",
            "review_note": "",
            "return_status": "pending",
            "return_q": "",
            "return_page": "1",
        }
        data.update(overrides)
        return data

    def create_submission(self):
        response = self.client.post("/contribute", data=self.submission_data(), follow_redirects=False)
        self.assertEqual(response.status_code, 302, response.get_data(as_text=True))
        location = response.headers["Location"]
        match = re.search(r"/contribute/([0-9]{8}-[0-9a-f]{12})", location)
        self.assertIsNotNone(match, location)
        return match.group(1), location

    def admin_token(self):
        return self.csrf("/admin?status=pending")

    def post_admin(self, submission_id, action, **overrides):
        data = self.admin_data(**overrides)
        data["csrf_token"] = self.admin_token()
        data["action"] = action
        return self.client.post(
            f"/admin/submissions/{submission_id}", data=data, follow_redirects=False
        )

    # ---------- tests ----------
    def test_admin_requires_login(self):
        response = self.client.get("/admin")
        self.assertEqual(response.status_code, 302)
        self.assertIn("/admin/login", response.headers["Location"])

    def test_wrong_password_rejected(self):
        response = self.login(password="wrong-password")
        self.assertEqual(response.status_code, 200)
        self.assertIn("账号或密码不正确", response.get_data(as_text=True))
        self.assertEqual(self.client.get("/admin").status_code, 302)

    def test_login_logout(self):
        response = self.login()
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/admin"))
        self.assertEqual(self.client.get("/admin").status_code, 200)

        token = self.csrf("/admin?status=pending")
        response = self.client.post("/admin/logout", data={"csrf_token": token})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(self.client.get("/admin").status_code, 302)

    def test_login_next_rejects_external_url(self):
        response = self.login(next_url="https://evil.example.com/phish")
        self.assertEqual(response.status_code, 302)
        self.assertTrue(response.headers["Location"].endswith("/admin"))

    def test_submission_requires_csrf(self):
        data = self.submission_data()
        data.pop("csrf_token")
        response = self.client.post("/contribute", data=data)
        self.assertEqual(response.status_code, 400)
        self.assertEqual(store.counts()["all"], 0)

    def test_submission_privacy_and_receipt(self):
        submission_id, location = self.create_submission()
        record = store.get_submission(submission_id)
        self.assertEqual(record["status"], "pending")
        self.assertTrue(record["consent"])

        response = self.client.get(location)
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        self.assertIn(submission_id, html)
        self.assertIn("投稿已收到", html)
        # 联系方式只给管理员看，不应出现在公开回执页
        self.assertNotIn("test@example.com", html)

    def test_full_review_publish_flow(self):
        submission_id, location = self.create_submission()
        self.assertIn("new=1", location)

        self.assertEqual(self.login().status_code, 302)
        response = self.client.get("/admin?status=pending")
        html = response.get_data(as_text=True)
        self.assertIn(submission_id, html)
        self.assertIn("测试同学", html)
        self.assertIn("test@example.com", html)

        response = self.post_admin(submission_id, "approve")
        self.assertEqual(response.status_code, 302, response.get_data(as_text=True))
        self.assertEqual(store.get_submission(submission_id)["status"], "approved")

        response = self.post_admin(submission_id, "publish")
        self.assertEqual(response.status_code, 302, response.get_data(as_text=True))
        published = store.get_submission(submission_id)
        self.assertEqual(published["status"], "published")
        self.assertTrue(published["published_at"])

        stories = self.client.get("/stories")
        self.assertEqual(stories.status_code, 200)
        self.assertIn("乌台诗案后谪居黄州", stories.get_data(as_text=True))

        detail = self.client.get(f"/stories/{submission_id}")
        self.assertEqual(detail.status_code, 200)
        self.assertIn("元丰二年", detail.get_data(as_text=True))
        self.assertNotIn("test@example.com", detail.get_data(as_text=True))

    def test_rejected_note_visible_to_submitter(self):
        submission_id, _ = self.create_submission()
        self.login()
        response = self.post_admin(submission_id, "reject", review_note="来源不足，请补充史料链接。")
        self.assertEqual(response.status_code, 302)
        record = store.get_submission(submission_id)
        self.assertEqual(record["status"], "rejected")

        receipt = self.client.get(f"/contribute/{submission_id}")
        html = receipt.get_data(as_text=True)
        self.assertIn("来源不足，请补充史料链接。", html)
        self.assertIn("审核未通过", html)

    def test_pending_story_is_not_public(self):
        submission_id, _ = self.create_submission()
        self.assertEqual(self.client.get(f"/stories/{submission_id}").status_code, 404)
        self.assertEqual(self.client.get("/stories").status_code, 200)

    def test_invalid_coordinates_keep_record_pending(self):
        submission_id, _ = self.create_submission()
        self.login()
        response = self.post_admin(submission_id, "approve", latitude="999")
        self.assertEqual(response.status_code, 400)
        self.assertEqual(store.get_submission(submission_id)["status"], "pending")
        self.assertIn("纬度必须在", response.get_data(as_text=True))

    def test_honeypot_blocks_spam(self):
        response = self.client.post(
            "/contribute", data=self.submission_data(website="http://spam.example.com")
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(store.counts()["all"], 0)

    def test_hourly_rate_limit(self):
        app_module.config.SUBMISSIONS_PER_HOUR = 1
        response = self.client.post("/contribute", data=self.submission_data())
        self.assertEqual(response.status_code, 302)
        response = self.client.post("/contribute", data=self.submission_data())
        self.assertEqual(response.status_code, 400)
        self.assertIn("提交过于频繁", response.get_data(as_text=True))
        self.assertEqual(store.counts()["all"], 1)

    def test_export_csv(self):
        self.create_submission()
        self.login()
        response = self.client.get("/admin/export.csv")
        self.assertEqual(response.status_code, 200)
        self.assertIn("text/csv", response.headers["Content-Type"])
        body = response.get_data(as_text=True)
        self.assertTrue(body.startswith("\ufeff"))
        self.assertIn("苏轼", body)
        self.assertIn("test@example.com", body)

    def test_password_change_disabled_when_env_managed(self):
        self.login()
        response = self.client.get("/admin/password")
        self.assertEqual(response.status_code, 200)
        self.assertIn("由环境变量管理", response.get_data(as_text=True))

    def test_admin_post_requires_csrf(self):
        submission_id, _ = self.create_submission()
        self.login()
        response = self.client.post(
            f"/admin/submissions/{submission_id}", data=self.admin_data(action="approve")
        )
        self.assertEqual(response.status_code, 400)
        self.assertEqual(store.get_submission(submission_id)["status"], "pending")


if __name__ == "__main__":
    unittest.main(verbosity=2)
