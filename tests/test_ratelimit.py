import os
import sys
import types
import unittest
from types import SimpleNamespace
from pathlib import Path

# Ensure project root is on sys.path
ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

# Minimal env to satisfy settings import
os.environ.setdefault("PASSWORD_SALT", "test-salt")
os.environ.setdefault("JWT_SECRET_KEY", "test-secret")

# Stub app.user.models to avoid importing tortoise-orm in unit tests
fake_user_models = types.ModuleType("app.user.models")


class _User:
    pass


fake_user_models.User = _User
sys.modules.setdefault("app.user.models", fake_user_models)

# Stub app.user.service.token to avoid jose dependency in unit tests
fake_token = types.ModuleType("app.user.service.token")


async def _get_current_user():
    raise RuntimeError("stub")


async def _get_optional_user():
    return None


fake_token.get_current_user = _get_current_user
fake_token.get_optional_user = _get_optional_user
sys.modules.setdefault("app.user.service.token", fake_token)

import app.common.ratelimit as ratelimit


class DummyRequest:
    def __init__(self, host: str, headers: dict[str, str] | None = None):
        self.client = SimpleNamespace(host=host)
        self.headers = headers or {}


class DummyWebSocket:
    def __init__(self):
        self.sent = []
        self.closed = []

    async def send_json(self, payload):
        self.sent.append(payload)

    async def close(self, code: int = 1000):
        self.closed.append(code)


class FakeLimiter:
    def __init__(self):
        self.calls = []

    async def enforce(
        self, name: str, identifier: str, limit: int, window_seconds: int
    ):
        self.calls.append((name, identifier, limit, window_seconds))


class RateLimitTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        # Preserve globals we may patch
        self._orig_limiter = ratelimit.limiter
        self._orig_trust_proxy = getattr(
            ratelimit.settings, "TRUST_PROXY_HEADERS", False
        )
        self._orig_trusted_nets = ratelimit._TRUSTED_PROXY_NETS

    def tearDown(self):
        ratelimit.limiter = self._orig_limiter
        ratelimit.settings.TRUST_PROXY_HEADERS = self._orig_trust_proxy
        ratelimit._TRUSTED_PROXY_NETS = self._orig_trusted_nets

    def test_get_client_ip_no_trust(self):
        ratelimit.settings.TRUST_PROXY_HEADERS = False
        req = DummyRequest("10.0.0.1", {"x-forwarded-for": "1.2.3.4"})
        self.assertEqual(ratelimit.get_client_ip(req), "10.0.0.1")

    def test_get_client_ip_trusted_proxy_uses_xff(self):
        ratelimit.settings.TRUST_PROXY_HEADERS = True
        ratelimit._TRUSTED_PROXY_NETS = [ratelimit.ipaddress.ip_network("10.0.0.0/24")]
        req = DummyRequest("10.0.0.1", {"x-forwarded-for": "1.2.3.4, 5.6.7.8"})
        self.assertEqual(ratelimit.get_client_ip(req), "1.2.3.4")

    def test_get_client_ip_untrusted_proxy_ignores_xff(self):
        ratelimit.settings.TRUST_PROXY_HEADERS = True
        ratelimit._TRUSTED_PROXY_NETS = [
            ratelimit.ipaddress.ip_network("192.168.0.0/24")
        ]
        req = DummyRequest("10.0.0.1", {"x-forwarded-for": "1.2.3.4"})
        self.assertEqual(ratelimit.get_client_ip(req), "10.0.0.1")

    async def test_rate_limit_ip_dependency_calls_limiter(self):
        fake = FakeLimiter()
        ratelimit.limiter = fake
        ratelimit.settings.TRUST_PROXY_HEADERS = False

        dep = ratelimit.rate_limit_ip("login", 10, 60)
        await dep(DummyRequest("8.8.8.8"))
        self.assertEqual(fake.calls, [("login", "ip:8.8.8.8", 10, 60)])

    async def test_rate_limit_user_dependency_calls_limiter(self):
        fake = FakeLimiter()
        ratelimit.limiter = fake
        user = SimpleNamespace(id=123)

        dep = ratelimit.rate_limit_user("map_create", 5, 60)
        await dep(DummyRequest("1.1.1.1"), current_user=user)
        self.assertEqual(fake.calls, [("map_create", "user:123", 5, 60)])

    async def test_rate_limit_user_or_ip_uses_user_when_present(self):
        fake = FakeLimiter()
        ratelimit.limiter = fake
        user = SimpleNamespace(id=55)

        dep = ratelimit.rate_limit_user_or_ip("presence", 120, 60)
        await dep(DummyRequest("9.9.9.9"), current_user=user)
        self.assertEqual(fake.calls, [("presence", "user:55", 120, 60)])

    async def test_rate_limit_user_or_ip_uses_ip_when_anonymous(self):
        fake = FakeLimiter()
        ratelimit.limiter = fake
        ratelimit.settings.TRUST_PROXY_HEADERS = False

        dep = ratelimit.rate_limit_user_or_ip("presence", 120, 60)
        await dep(DummyRequest("9.9.9.9"), current_user=None)
        self.assertEqual(fake.calls, [("presence", "ip:9.9.9.9", 120, 60)])

    async def test_enforce_raises_http_429_when_over_limit(self):
        limiter = ratelimit.RateLimiter("redis://localhost")

        async def fake_hit(name, identifier, window_seconds):
            return 6, 12  # current > limit

        limiter.hit = fake_hit  # type: ignore[assignment]

        with self.assertRaises(ratelimit.HTTPException) as ctx:
            await limiter.enforce("login", "ip:1.2.3.4", limit=5, window_seconds=60)

        self.assertEqual(
            ctx.exception.status_code, ratelimit.status.HTTP_429_TOO_MANY_REQUESTS
        )
        self.assertIn("Retry-After", ctx.exception.headers)

    async def test_enforce_ws_sends_error_and_closes(self):
        limiter = ratelimit.RateLimiter("redis://localhost")

        async def fake_hit(name, identifier, window_seconds):
            return 11, 30

        limiter.hit = fake_hit  # type: ignore[assignment]
        ws = DummyWebSocket()

        ok = await limiter.enforce_ws(
            "ws_connect_ip",
            "ip:1.2.3.4",
            limit=10,
            window_seconds=60,
            websocket=ws,
        )

        self.assertFalse(ok)
        self.assertEqual(len(ws.sent), 1)
        self.assertEqual(ws.closed, [1008])


if __name__ == "__main__":
    unittest.main()
