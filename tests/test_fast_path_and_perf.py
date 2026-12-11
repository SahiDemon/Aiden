"""Tests for conservative local fast-path router and non-blocking command history logging."""
from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, MagicMock

import pytest

from src.core.fast_path import match_fast_path
from src.execution.command_executor import CommandExecutor


def test_fast_path_matches_common_single_commands():
    plan = match_fast_path("open notepad")
    assert plan is not None
    assert plan["commands"] == [{"type": "launch_app", "params": {"name": "notepad.exe"}}]

    boost = match_fast_path("boost my PC!")
    assert boost is not None
    assert boost["commands"] == [{"type": "game_booster", "params": {"action": "boost"}}]

    restore = match_fast_path("restore my apps")
    assert restore is not None
    assert restore["commands"] == [{"type": "game_booster", "params": {"action": "restore"}}]

    vol = match_fast_path("set volume to 45%")
    assert vol is not None
    assert vol["commands"] == [{"type": "system_control", "params": {"action": "audio.set_volume", "level": 45}}]

    fan = match_fast_path("turn off the fan")
    assert fan is not None
    assert fan["commands"] == [{"type": "fan_control", "params": {"control_id": "power", "target": "off"}}]

    lock = match_fast_path("lock pc")
    assert lock is not None
    assert lock["commands"] == [{"type": "system_command", "params": {"action": "lock"}}]


def test_fast_path_defers_complex_multi_delayed_or_followup_phrases_to_llm():
    assert match_fast_path("open notepad and chrome") is None
    assert match_fast_path("turn off the fan in 5 minutes") is None
    assert match_fast_path("open notepad then lock pc") is None
    assert match_fast_path("can you open notepad?") is None
    assert match_fast_path("don't open notepad") is None
    assert match_fast_path("open some unknown random game") is None
    assert match_fast_path("open notepad", context={"expecting_followup": True}) is None
    assert match_fast_path("open notepad", context={"pending_clarification": True}) is None


@pytest.mark.asyncio
async def test_command_executor_does_not_block_on_slow_db_log(monkeypatch):
    executor = CommandExecutor()
    monkeypatch.setattr(executor, "_handle_launch_app", AsyncMock(return_value=True))

    log_called = asyncio.Event()

    async def _slow_log_command(**kwargs):
        await asyncio.sleep(0.5)
        log_called.set()

    fake_db = MagicMock()
    fake_db.log_command = _slow_log_command
    monkeypatch.setattr("src.execution.command_executor.get_db_client", AsyncMock(return_value=fake_db))

    t0 = time.perf_counter()
    res = await executor.execute({"type": "launch_app", "params": {"name": "notepad.exe"}})
    elapsed = time.perf_counter() - t0

    assert res["success"] is True
    assert elapsed < 0.2  # returned immediately without waiting 500 ms for Neon DB write
    await asyncio.wait_for(log_called.wait(), timeout=1.5)


@pytest.mark.parametrize("phrase", [
    "boost my pc", "Boost my computer.", "please boost my PC", "can you boost my pc",
    "hey aiden, boost my pc", "could you please boost my computer for me", "boost my system",
    "optimize my pc", "optimise my computer", "speed up my pc", "speed up my computer please",
    "game mode", "turn on game mode", "turn game mode on", "enable gaming mode", "activate game mode",
    "get my pc ready for gaming", "I need you to boost my pc",
])
def test_fast_path_tolerates_boost_phrasings(phrase):
    plan = match_fast_path(phrase)
    assert plan is not None, phrase
    assert plan["commands"] == [{"type": "game_booster", "params": {"action": "boost"}}]


@pytest.mark.parametrize("phrase", [
    "turn off game mode", "please turn off game mode", "restore my apps", "can you restore my apps",
    "disable gaming mode", "undo the boost", "unboost",
])
def test_fast_path_tolerates_restore_phrasings(phrase):
    plan = match_fast_path(phrase)
    assert plan is not None, phrase
    assert plan["commands"] == [{"type": "game_booster", "params": {"action": "restore"}}]


@pytest.mark.parametrize("phrase", [
    "clean my memory", "free up ram", "please free up my ram", "clear the cache", "clean up memory",
    "can you free up some ram", "flush the standby memory",
])
def test_fast_path_matches_clean_memory(phrase):
    plan = match_fast_path(phrase)
    assert plan is not None, phrase
    assert plan["commands"] == [{"type": "game_booster", "params": {"action": "clean_memory"}}]


@pytest.mark.parametrize("phrase", [
    "boost my pc and open chrome", "boost my pc in 5 minutes", "don't boost my pc", "should I boost my pc?",
    "what does game mode do", "boost my volume", "boost my pc, then lock it", "clean my room",
    "speed up the video", "free up my afternoon", "boost my pc for 10 minutes",
])
def test_fast_path_stays_conservative_for_boost_lookalikes(phrase):
    assert match_fast_path(phrase) is None, phrase


def test_fast_path_normalises_curly_apostrophes():
    plan = match_fast_path("let\u2019s boost my pc")
    assert plan is not None
    assert plan["commands"] == [{"type": "game_booster", "params": {"action": "boost"}}]


@pytest.mark.parametrize("phrase", ["turn game mode", "turn the game mode", "switch gaming mode", "put game mode"])
def test_fast_path_leaves_direction_less_game_mode_to_the_planner(phrase):
    assert match_fast_path(phrase) is None


@pytest.mark.parametrize("phrase,action", [
    ("turn game mode off", "restore"), ("switch off the gaming mode", "restore"),
    ("turn game mode on", "boost"), ("switch on gaming mode", "boost"),
])
def test_fast_path_game_mode_direction(phrase, action):
    plan = match_fast_path(phrase)
    assert plan is not None and plan["commands"][0]["params"]["action"] == action
