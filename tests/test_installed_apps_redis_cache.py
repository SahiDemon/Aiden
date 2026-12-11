"""The installed-apps scan must really be written to Redis (the wrapper's set() takes ttl=, not ex=)."""
from __future__ import annotations

import asyncio
import inspect

from src.database.redis_client import RedisClient
from src.utils import system_context
from src.utils.system_context import SystemContextProvider


def test_installed_apps_scan_is_cached_in_redis(monkeypatch, tmp_path):
    written = {}

    class FakeRedis:
        async def get(self, key):
            return None

        async def set(self, key, value, ttl=None):  # exactly RedisClient.set's parameters
            written[key] = (value, ttl)

    assert list(inspect.signature(RedisClient.set).parameters)[1:] == ["key", "value", "ttl"]

    async def fake_client():
        return FakeRedis()

    monkeypatch.setattr(system_context, "get_redis_client", fake_client)
    provider = SystemContextProvider()
    monkeypatch.setattr(SystemContextProvider, "CACHE_FILE", str(tmp_path / "apps.json"))
    monkeypatch.setattr(provider, "_get_registry_apps", lambda: {"demo": {"display_name": "Demo"}})
    monkeypatch.setattr(provider, "_get_startmenu_apps", lambda: {})

    apps = asyncio.run(provider.get_installed_apps(force_refresh=True))

    assert "demo" in apps
    assert "system:installed_apps" in written
    assert written["system:installed_apps"][1] == SystemContextProvider.CACHE_TTL
