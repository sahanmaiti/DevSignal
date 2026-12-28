"""Redis is optional. An outage may cost one short wait, never one per request."""

import asyncio
import socket
import time

import storage.cache as cache_module
from storage.cache import RedisCache


def test_a_silent_redis_costs_one_short_wait(monkeypatch):
    # It accepts the connection and never answers, like a hung server.
    with socket.create_server(("127.0.0.1", 0)) as silent:
        monkeypatch.setattr(cache_module, "REDIS_URL", f"redis://127.0.0.1:{silent.getsockname()[1]}/0")

        async def three_requests():
            cache = RedisCache()
            for _ in range(3):
                assert await cache.get("stats") is None
                await cache.set("stats", {"total_jobs": 1})

        started = time.monotonic()
        asyncio.run(asyncio.wait_for(three_requests(), timeout=10))
        assert time.monotonic() - started < 3


def test_the_cache_returns_after_an_outage(monkeypatch):
    class Redis:
        def __init__(self):
            self.up = False
            self.rows = {}

        async def ping(self):
            if not self.up:
                raise ConnectionError("down")

        async def get(self, key):
            await self.ping()
            return self.rows.get(key)

        async def setex(self, key, ttl, value):
            await self.ping()
            self.rows[key] = value

    server = Redis()
    monkeypatch.setattr(cache_module, "REDIS_URL", "redis://cache.invalid/0")
    monkeypatch.setattr(cache_module.aioredis, "from_url", lambda *args, **kwargs: server)

    async def scenario():
        cache = RedisCache()
        await cache.set("stats", 1)
        assert server.rows == {}
        server.up = True
        await cache.set("stats", 1)
        assert server.rows == {}, "retried before the pause ended"
        monkeypatch.setattr(cache_module.time, "monotonic", lambda: cache._retry_at + 1)
        await cache.set("stats", 1)
        assert await cache.get("stats") == 1

    asyncio.run(scenario())
