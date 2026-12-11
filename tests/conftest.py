"""Hermetic defaults: tests must not need a developer's real .env.

Only applied when no project .env exists, so a configured checkout keeps using its own settings.
"""
import os
from pathlib import Path

if not (Path(__file__).resolve().parents[1] / ".env").exists():
    os.environ.setdefault("GEMINI_API_KEY", "test-key")
    os.environ.setdefault("NEON_DATABASE_URL", "postgresql://test:test@localhost/test")
    os.environ.setdefault("REDIS_URL", "redis://localhost:6379")


import logging

import pytest


@pytest.fixture(autouse=True)
def _keep_audit_log_out_of_real_logs(monkeypatch):
    """Tests must not append to the real logs/remote_audit.jsonl."""
    import src.utils.audit as audit

    quiet = logging.getLogger("aiden.remote_audit.tests")
    quiet.propagate = False
    quiet.addHandler(logging.NullHandler())
    monkeypatch.setattr(audit, "_logger", quiet)


@pytest.fixture(autouse=True)
def _keep_tts_disk_cache_out_of_the_repo(monkeypatch, tmp_path):
    """A source run keeps user data in the repo, so tests must not fill cache/tts there."""
    import src.speech.tts_disk_cache as tts_disk_cache

    monkeypatch.setattr(tts_disk_cache, "data_path", lambda *parts: tmp_path.joinpath(*parts))
