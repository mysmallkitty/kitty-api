import importlib
import os
import sys
import time
import unittest
import asyncio
from pathlib import Path

# Ensure project root is on sys.path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Minimal env to satisfy settings import
os.environ.setdefault("PASSWORD_SALT", "test-salt")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")


def _import_real_module(module_name: str):
    module = sys.modules.get(module_name)
    module_file = getattr(module, "__file__", "") if module else ""
    if module is not None and module_file:
        return importlib.import_module(module_name)
    sys.modules.pop(module_name, None)
    return importlib.import_module(module_name)


settings = _import_real_module("settings")
user_models = _import_real_module("app.user.models")
token_service = _import_real_module("app.user.service.token")
map_models = _import_real_module("app.maps.models")
report_models = _import_real_module("app.reports.models")
reports_router = _import_real_module("app.reports.router")
redis_services = _import_real_module("app.records.redis_services")
main = _import_real_module("main")

from httpx import ASGITransport, AsyncClient
from tortoise import Tortoise

User = user_models.User
Map = map_models.Map
Report = report_models.Report
create_access_token = token_service.create_access_token
chat_buffer_service = redis_services.chat_buffer_service


class ReportsIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.loop = asyncio.new_event_loop()
        asyncio.set_event_loop(cls.loop)

    @classmethod
    def tearDownClass(cls):
        try:
            cls.loop.run_until_complete(Tortoise.close_connections())
        except Exception:
            pass
        cls.loop.close()

    def _run(self, coro):
        return self.loop.run_until_complete(coro)

    def setUp(self):
        self._db_ready = False
        self._redis_ready = False
        self._suffix = str(int(time.time() * 1000))
        self._redis_keys: list[str] = []
        self._user_ids: list[int] = []
        self._map_ids: list[int] = []
        self._report_ids: list[int] = []

        try:
            self._run(Tortoise.init(config=settings.TORTOISE_ORM))
            conn = Tortoise.get_connection("default")
            self._run(conn.execute_query("SELECT 1"))
            self._db_ready = True
        except Exception as exc:
            self.skipTest(f"database unavailable: {exc}")

        try:
            self._run(chat_buffer_service.redis.ping())
            self._redis_ready = True
        except Exception as exc:
            self.skipTest(f"redis unavailable: {exc}")

        self.reporter = User(
            username=f"it_reporter_{self._suffix}",
            email=f"it_reporter_{self._suffix}@example.com",
        )
        self.reporter.set_password("password123")
        self._run(self.reporter.save())
        self._user_ids.append(self.reporter.id)

        self.target = User(
            username=f"it_target_{self._suffix}",
            email=f"it_target_{self._suffix}@example.com",
        )
        self.target.set_password("password123")
        self._run(self.target.save())
        self._user_ids.append(self.target.id)

        self.map_obj = self._run(
            Map.create(
            title=f"it_map_{self._suffix}",
            detail="integration test map",
            creator=self.reporter,
        )
        )
        self._map_ids.append(self.map_obj.id)

        self.chat_key = chat_buffer_service._key(self.map_obj.id)
        self._redis_keys.append(self.chat_key)
        self._run(chat_buffer_service.redis.delete(self.chat_key))

        self.token = create_access_token(self.reporter.id)
        self.headers = {"Authorization": f"Bearer {self.token}"}

        async def _override_current_user():
            return self.reporter

        reports_router.User = User
        main.app.dependency_overrides[reports_router.get_current_user] = (
            _override_current_user
        )

    def tearDown(self):
        if self._redis_ready:
            for key in self._redis_keys:
                self._run(chat_buffer_service.redis.delete(key))
            now = int(time.time())
            keys = [
                f"rl:report_create_minute:user:{uid}:{(now // 60) * 60}"
                for uid in self._user_ids
            ] + [
                f"rl:report_create_day:user:{uid}:{(now // 86400) * 86400}"
                for uid in self._user_ids
            ]
            if keys:
                self._run(chat_buffer_service.redis.delete(*keys))

        if self._db_ready:
            if self._report_ids:
                self._run(Report.filter(id__in=self._report_ids).delete())
            if self._map_ids:
                self._run(Map.filter(id__in=self._map_ids).delete())
            if self._user_ids:
                self._run(User.filter(id__in=self._user_ids).delete())
            self._run(Tortoise.close_connections())

        main.app.dependency_overrides.clear()

    def _client(self):
        return AsyncClient(
            transport=ASGITransport(app=main.app),
            base_url="http://testserver",
        )

    async def _fetch_report(self, report_id: int):
        return await Report.get(id=report_id)

    async def _post(self, url: str, *, json: dict):
        async with self._client() as client:
            return await client.post(url, json=json, headers=self.headers)

    async def _get(self, url: str):
        async with self._client() as client:
            return await client.get(url, headers=self.headers)

    def test_create_map_report_via_http(self):
        response = self._run(
            self._post(
                "/api/v1/reports/",
                json={
                    "target_type": "map",
                    "target_id": self.map_obj.id,
                    "reason": "spam",
                    "detail": "bad map",
                },
            )
        )

        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self._report_ids.append(body["id"])
        self.assertEqual(body["target_type"], "map")
        self.assertEqual(body["map_id"], self.map_obj.id)
        self.assertIsNone(body["chat_snapshot"])

        report = self._run(self._fetch_report(body["id"]))
        self.assertEqual(report.reason, "spam")

    def test_create_chat_report_captures_redis_snapshot_via_http(self):
        self._run(
            chat_buffer_service.push_message(
                self.map_obj.id, self.target.id, "offending line 1"
            )
        )
        self._run(
            chat_buffer_service.push_message(
                self.map_obj.id, self.target.id, "OFFENDING line 2"
            )
        )
        self._run(
            chat_buffer_service.push_message(
                self.map_obj.id, self.reporter.id, "innocent line"
            )
        )

        response = self._run(
            self._post(
                "/api/v1/reports/",
                json={
                    "target_type": "chat",
                    "map_id": self.map_obj.id,
                    "reported_user_id": self.target.id,
                    "match_text": "offending",
                    "reason": "chat_abuse",
                    "detail": "chat evidence",
                },
            )
        )

        self.assertEqual(response.status_code, 201, response.text)
        body = response.json()
        self._report_ids.append(body["id"])
        self.assertEqual(body["target_type"], "chat")
        self.assertEqual(body["reported_user_id"], self.target.id)
        self.assertEqual(len(body["chat_snapshot"]), 2)
        self.assertEqual(
            [item["text"] for item in body["chat_snapshot"]],
            ["offending line 1", "OFFENDING line 2"],
        )

        report = self._run(self._fetch_report(body["id"]))
        self.assertEqual(len(report.chat_snapshot), 2)

    def test_create_duplicate_open_report_returns_409(self):
        first = self._run(
            self._post(
                "/api/v1/reports/",
                json={
                    "target_type": "user",
                    "target_id": self.target.id,
                    "reason": "abuse",
                    "detail": "first report",
                },
            )
        )
        second = self._run(
            self._post(
                "/api/v1/reports/",
                json={
                    "target_type": "user",
                    "target_id": self.target.id,
                    "reason": "abuse",
                    "detail": "duplicate report",
                },
            )
        )

        self.assertEqual(first.status_code, 201, first.text)
        self._report_ids.append(first.json()["id"])
        self.assertEqual(second.status_code, 409, second.text)
        self.assertEqual(second.json()["detail"], "Duplicate open report exists")

    def test_get_my_reports_returns_created_reports(self):
        created_ids = []
        for reason in ("spam", "abuse"):
            response = self._run(
                self._post(
                    "/api/v1/reports/",
                    json={
                        "target_type": "map",
                        "target_id": self.map_obj.id,
                        "reason": reason,
                        "detail": reason,
                    },
                )
            )
            self.assertEqual(response.status_code, 201, response.text)
            report_id = response.json()["id"]
            created_ids.append(report_id)
            self._report_ids.append(report_id)

        response = self._run(self._get("/api/v1/reports/me"))

        self.assertEqual(response.status_code, 200, response.text)
        body = response.json()
        returned_ids = [item["id"] for item in body]
        self.assertEqual(returned_ids[:2], list(reversed(created_ids)))


if __name__ == "__main__":
    unittest.main()
