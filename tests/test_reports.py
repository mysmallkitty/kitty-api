import os
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

# Ensure project root is on sys.path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Minimal env to satisfy settings import
os.environ.setdefault("PASSWORD_SALT", "test-salt")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

from fastapi import HTTPException

import app.play.manager as play_manager
import app.reports.router as reports_router
from app.reports.models import ReportStatus, ReportTargetType
from app.reports.schemas import ReportCreateRequest


class _FakeQuery:
    def __init__(self, result=None, exists_result=False):
        self.result = result if result is not None else []
        self.exists_result = exists_result
        self.calls = []

    def filter(self, **kwargs):
        self.calls.append(("filter", kwargs))
        return self

    def order_by(self, *args):
        self.calls.append(("order_by", args))
        return self

    def offset(self, value):
        self.calls.append(("offset", value))
        return self

    async def limit(self, value):
        self.calls.append(("limit", value))
        return self.result

    async def exists(self):
        self.calls.append(("exists", None))
        return self.exists_result


class ReportsTests(unittest.IsolatedAsyncioTestCase):
    def test_filter_chat_snapshot_filters_by_user_and_text(self):
        messages = [
            {"user_id": 1, "text": "hello there"},
            {"user_id": 2, "text": "target phrase"},
            {"user_id": 2, "text": "other text"},
        ]

        filtered = reports_router._filter_chat_snapshot(
            messages, reported_user_id=2, match_text="TARGET"
        )

        self.assertEqual(filtered, [{"user_id": 2, "text": "target phrase"}])

    async def test_validate_duplicate_open_report_raises_409(self):
        payload = ReportCreateRequest(
            target_type=ReportTargetType.MAP,
            target_id=11,
            reason="spam",
            detail="duplicate",
        )
        fake_query = _FakeQuery(exists_result=True)

        with patch.object(reports_router.Report, "filter", return_value=fake_query):
            with self.assertRaises(HTTPException) as ctx:
                await reports_router._validate_duplicate_open_report(
                    reporter_id=1,
                    payload=payload,
                    map_obj=SimpleNamespace(id=11),
                    reported_user=None,
                )

        self.assertEqual(ctx.exception.status_code, 409)

    async def test_create_map_report_creates_report(self):
        payload = ReportCreateRequest(
            target_type=ReportTargetType.MAP,
            target_id=10,
            reason="spam",
            detail="bad map",
        )
        current_user = SimpleNamespace(id=1)
        map_obj = SimpleNamespace(id=10)
        created_report = SimpleNamespace(id=101, map_id=10, reported_user_id=None)

        with patch.object(
            reports_router.Map, "get_or_none", AsyncMock(return_value=map_obj)
        ), patch.object(
            reports_router, "_validate_duplicate_open_report", AsyncMock()
        ) as validate_mock, patch.object(
            reports_router.Report, "create", AsyncMock(return_value=created_report)
        ) as create_mock:
            result = await reports_router.create_report(payload, current_user)

        self.assertIs(result, created_report)
        validate_mock.assert_awaited_once()
        create_mock.assert_awaited_once_with(
            reporter=current_user,
            target_type=payload.target_type,
            map=map_obj,
            reported_user=None,
            reason="spam",
            detail="bad map",
            chat_snapshot=None,
        )

    async def test_create_user_report_missing_target_raises_404(self):
        payload = ReportCreateRequest(
            target_type=ReportTargetType.USER,
            target_id=404,
            reason="abuse",
            detail="bad user",
        )

        with patch.object(
            reports_router.User,
            "get_or_none",
            AsyncMock(return_value=None),
            create=True,
        ):
            with self.assertRaises(HTTPException) as ctx:
                await reports_router.create_report(payload, SimpleNamespace(id=1))

        self.assertEqual(ctx.exception.status_code, 404)
        self.assertEqual(ctx.exception.detail, "User not found")

    async def test_create_chat_report_collects_filtered_snapshot(self):
        payload = ReportCreateRequest(
            target_type=ReportTargetType.CHAT,
            map_id=7,
            reported_user_id=99,
            match_text="abuse",
            reason="chat_abuse",
            detail="bad chat",
        )
        current_user = SimpleNamespace(id=1)
        map_obj = SimpleNamespace(id=7)
        reported_user = SimpleNamespace(id=99)
        messages = (
            [{"user_id": 88, "text": "abuse but wrong user"}]
            + [{"user_id": 99, "text": f"abuse line {i}"} for i in range(120)]
            + [{"user_id": 99, "text": "clean line"}]
        )

        async def create_report_mock(**kwargs):
            return SimpleNamespace(**kwargs)

        with patch.object(
            reports_router.Map, "get_or_none", AsyncMock(return_value=map_obj)
        ), patch.object(
            reports_router.User,
            "get_or_none",
            AsyncMock(return_value=reported_user),
            create=True,
        ), patch.object(
            reports_router.chat_buffer_service,
            "get_messages",
            AsyncMock(return_value=messages),
        ), patch.object(
            reports_router, "_validate_duplicate_open_report", AsyncMock()
        ), patch.object(
            reports_router.Report, "create", AsyncMock(side_effect=create_report_mock)
        ):
            result = await reports_router.create_report(payload, current_user)

        self.assertEqual(len(result.chat_snapshot), 100)
        self.assertEqual(result.chat_snapshot[0]["text"], "abuse line 20")
        self.assertEqual(result.chat_snapshot[-1]["text"], "abuse line 119")

    async def test_get_my_reports_applies_order_and_paging(self):
        fake_result = [SimpleNamespace(id=3), SimpleNamespace(id=2)]
        fake_query = _FakeQuery(result=fake_result)

        with patch.object(reports_router.Report, "filter", return_value=fake_query):
            result = await reports_router.get_my_reports(
                limit=2,
                offset=5,
                current_user=SimpleNamespace(id=1),
            )

        self.assertEqual(result, fake_result)
        self.assertEqual(
            fake_query.calls,
            [
                ("order_by", ("-id",)),
                ("offset", 5),
                ("limit", 2),
            ],
        )

    async def test_handle_chat_pushes_buffer_and_broadcasts_trimmed_message(self):
        websocket = SimpleNamespace()
        session = SimpleNamespace(map_id=5, user_id=7)
        text = "x" * 250

        with patch.object(
            play_manager.manager, "get_session", return_value=session
        ), patch.object(
            play_manager.chat_buffer_service, "push_message", AsyncMock()
        ) as push_mock, patch.object(
            play_manager.manager, "broadcast", AsyncMock()
        ) as broadcast_mock:
            await play_manager.handle_chat(
                websocket,
                "session-1",
                {"type": "chat", "text": text},
            )

        trimmed = "x" * 200
        push_mock.assert_awaited_once_with(5, 7, trimmed)
        broadcast_mock.assert_awaited_once()
        self.assertEqual(
            broadcast_mock.await_args.args[1],
            {"user_id": 7, "text": trimmed, "type": "chat"},
        )

    async def test_handle_chat_ignores_blank_messages(self):
        websocket = SimpleNamespace()
        session = SimpleNamespace(map_id=5, user_id=7)

        with patch.object(
            play_manager.manager, "get_session", return_value=session
        ), patch.object(
            play_manager.chat_buffer_service, "push_message", AsyncMock()
        ) as push_mock, patch.object(
            play_manager.manager, "broadcast", AsyncMock()
        ) as broadcast_mock:
            await play_manager.handle_chat(
                websocket,
                "session-1",
                {"type": "chat", "text": "   "},
            )

        push_mock.assert_not_awaited()
        broadcast_mock.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
