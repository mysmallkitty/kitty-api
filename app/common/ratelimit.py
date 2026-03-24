from __future__ import annotations

import ipaddress
import time
from typing import Iterable

import redis.asyncio as redis
from fastapi import Depends, HTTPException, Request, WebSocket, status

import settings
from app.user.models import User
from app.user.service.token import get_current_user, get_optional_user


_LUA_RATE_LIMIT = """
local current = redis.call("INCR", KEYS[1])
local ttl = redis.call("TTL", KEYS[1])
if ttl == -1 then
  redis.call("EXPIRE", KEYS[1], ARGV[1])
  ttl = ARGV[1]
end
if current == 1 then
  redis.call("EXPIRE", KEYS[1], ARGV[1])
  ttl = ARGV[1]
end
return {current, ttl}
"""


def _parse_trusted_proxies(values: Iterable[str]) -> list[ipaddress._BaseNetwork]:
    networks: list[ipaddress._BaseNetwork] = []
    for raw in values:
        value = raw.strip()
        if not value:
            continue
        try:
            if "/" in value:
                networks.append(ipaddress.ip_network(value, strict=False))
            else:
                networks.append(ipaddress.ip_network(f"{value}/32", strict=False))
        except ValueError:
            continue
    return networks


_TRUSTED_PROXY_NETS = _parse_trusted_proxies(getattr(settings, "TRUSTED_PROXY_IPS", []))


def _is_trusted_proxy(ip_str: str) -> bool:
    try:
        addr = ipaddress.ip_address(ip_str)
    except ValueError:
        return False
    for net in _TRUSTED_PROXY_NETS:
        if addr in net:
            return True
    return False


def _get_client_ip_from_headers(
    client_ip: str, headers: dict[str, str]
) -> str:
    if not getattr(settings, "TRUST_PROXY_HEADERS", False):
        return client_ip
    if not _is_trusted_proxy(client_ip):
        return client_ip
    xff = headers.get("x-forwarded-for")
    if not xff:
        return client_ip
    return xff.split(",", 1)[0].strip() or client_ip


def get_client_ip(request: Request) -> str:
    client_ip = request.client.host if request.client else "unknown"
    return _get_client_ip_from_headers(client_ip, dict(request.headers))


def get_client_ip_ws(websocket: WebSocket) -> str:
    client_ip = websocket.client.host if websocket.client else "unknown"
    return _get_client_ip_from_headers(client_ip, dict(websocket.headers))


class RateLimiter:
    def __init__(self, redis_url: str):
        self.redis = redis.Redis.from_url(redis_url, decode_responses=True)
        self._sha: str | None = None

    async def _call_script(self, key: str, window_seconds: int):
        if self._sha is None:
            self._sha = await self.redis.script_load(_LUA_RATE_LIMIT)
        try:
            return await self.redis.evalsha(self._sha, 1, key, window_seconds)
        except redis.exceptions.NoScriptError:
            self._sha = await self.redis.script_load(_LUA_RATE_LIMIT)
            return await self.redis.evalsha(self._sha, 1, key, window_seconds)

    async def hit(self, name: str, identifier: str, window_seconds: int):
        now = int(time.time())
        window_start = (now // window_seconds) * window_seconds
        key = f"rl:{name}:{identifier}:{window_start}"
        current, ttl = await self._call_script(key, window_seconds)
        return int(current), max(int(ttl), 0)

    async def enforce(
        self, name: str, identifier: str, limit: int, window_seconds: int
    ):
        current, retry_after = await self.hit(name, identifier, window_seconds)
        if current > limit:
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail={
                    "code": "RATE_LIMITED",
                    "message": "Too many requests",
                    "name": name,
                    "limit": limit,
                    "window": window_seconds,
                    "retry_after": retry_after,
                },
                headers={"Retry-After": str(retry_after)},
            )

    async def enforce_ws(
        self,
        name: str,
        identifier: str,
        limit: int,
        window_seconds: int,
        websocket: WebSocket,
    ) -> bool:
        current, retry_after = await self.hit(name, identifier, window_seconds)
        if current > limit:
            await websocket.send_json(
                {
                    "type": "error",
                    "message": "Rate limited",
                    "name": name,
                    "limit": limit,
                    "window": window_seconds,
                    "retry_after": retry_after,
                }
            )
            await websocket.close(code=1008)
            return False
        return True


limiter = RateLimiter(settings.REDIS_URL)


def rate_limit_ip(name: str, limit: int, window_seconds: int):
    async def dependency(request: Request):
        identifier = f"ip:{get_client_ip(request)}"
        await limiter.enforce(name, identifier, limit, window_seconds)

    return dependency


def rate_limit_user(name: str, limit: int, window_seconds: int):
    async def dependency(
        request: Request,
        current_user: User = Depends(get_current_user),
    ):
        identifier = f"user:{current_user.id}"
        await limiter.enforce(name, identifier, limit, window_seconds)

    return dependency


def rate_limit_user_or_ip(name: str, limit: int, window_seconds: int):
    async def dependency(
        request: Request,
        current_user: User | None = Depends(get_optional_user),
    ):
        if current_user:
            identifier = f"user:{current_user.id}"
        else:
            identifier = f"ip:{get_client_ip(request)}"
        await limiter.enforce(name, identifier, limit, window_seconds)

    return dependency

