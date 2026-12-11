"""App lookup: whole-name and prefix matches beat fuzzy look-alikes; autostart shortcuts are not apps."""
from __future__ import annotations

import asyncio

from src.utils.system_context import SystemContextProvider as SystemContext


def _context(apps):
    ctx = SystemContext.__new__(SystemContext)

    async def installed():
        return apps

    ctx.get_installed_apps = installed
    return ctx


def test_name_prefers_the_real_app_over_a_lookalike_script():
    apps = {
        "jellyfin media player": {"display_name": "Jellyfin Media Player"},
        "jellyfin.bat": {"display_name": "jellyfin.bat"},
    }
    found = asyncio.run(_context(apps).find_app("jellyfin"))
    assert found["display_name"] == "Jellyfin Media Player"


def test_exact_name_still_wins():
    apps = {"steam": {"display_name": "Steam"}, "steam link": {"display_name": "Steam Link"}}
    assert asyncio.run(_context(apps).find_app("steam"))["display_name"] == "Steam"


def test_unknown_name_returns_none():
    assert asyncio.run(_context({"notepad": {}}).find_app("zzzzzz")) is None
