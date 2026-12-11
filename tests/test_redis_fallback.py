"""Redis being unreachable must never stop Aiden: a local store answers, and the real Redis is used again later."""
from __future__ import annotations

import asyncio

import pytest
from redis import exceptions as redis_exceptions

from src.database import redis_client as module
from src.database.redis_client import RedisClient


class FakeRedis:
    """Stands in for the network client; `down` makes every call fail like a dropped connection."""

    def __init__(self):
        self.down = False
        self.data = {}

    def _check(self):
        if self.down:
            raise redis_exceptions.ConnectionError("connection forcibly closed")

    async def ping(self):
        self._check()
        return True

    async def get(self, key):
        self._check()
        return self.data.get(key)

    async def setex(self, key, ttl, value):
        self._check()
        self.data[key] = value
        return True

    async def set(self, key, value, **_):
        self._check()
        self.data[key] = value
        return True

    async def close(self):
        return None


@pytest.fixture(autouse=True)
def fresh_memory(monkeypatch):
    monkeypatch.setattr(module, "_memory_text", module._MemoryStore())
    monkeypatch.setattr(module, "_memory_binary", module._MemoryStore())
    monkeypatch.setattr(module, "_RECOVERY_CHECK_SECONDS", 0.05)


def make_client(monkeypatch, fake):
    async def from_url(*args, **kwargs):
        return fake

    monkeypatch.setattr(module.aioredis, "from_url", from_url)
    return RedisClient()


def test_unreachable_redis_at_startup_does_not_raise_and_uses_local_store(monkeypatch):
    fake = FakeRedis()
    fake.down = True

    async def run():
        client = make_client(monkeypatch, fake)
        await client.connect()  # used to raise and abort service start-up
        assert client.degraded
        await client.set("k", "v", ttl=60)
        assert await client.get("k") == "v"
        client._recover_task.cancel()

    asyncio.run(run())


def test_a_connection_that_drops_mid_session_switches_to_local_at_once(monkeypatch):
    fake = FakeRedis()

    async def run():
        client = make_client(monkeypatch, fake)
        await client.connect()
        assert not client.degraded
        await client.set("a", "1", ttl=60)
        assert fake.data["a"] == "1"
        fake.down = True
        await client.set("b", "2", ttl=60)  # fails on the network, lands in the local store
        assert client.degraded
        assert await client.get("b") == "2"
        client._recover_task.cancel()

    asyncio.run(run())


def test_it_goes_back_to_the_real_redis_when_it_answers_again(monkeypatch):
    fake = FakeRedis()
    fake.down = True

    async def run():
        client = make_client(monkeypatch, fake)
        await client.connect()
        assert client.degraded
        fake.down = False
        for _ in range(60):
            await asyncio.sleep(0.05)
            if not client.degraded:
                break
        assert not client.degraded
        await client.set("c", "3", ttl=60)
        assert fake.data["c"] == "3"

    asyncio.run(run())


def test_memory_store_expires_and_is_bounded():
    store = module._MemoryStore(max_entries=2)

    async def run():
        await store.setex("x", 0.01, "1")
        await asyncio.sleep(0.03)
        assert await store.get("x") is None
        for i in range(4):
            await store.set(f"k{i}", i)
        assert await store.dbsize() == 2

    asyncio.run(run())
