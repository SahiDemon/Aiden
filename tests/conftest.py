"""Hermetic defaults: tests must not need a developer's real .env.

Only applied when no project .env exists, so a configured checkout keeps using its own settings.
"""
import os
from pathlib import Path

if not (Path(__file__).resolve().parents[1] / ".env").exists():
    os.environ.setdefault("GEMINI_API_KEY", "test-key")
    os.environ.setdefault("NEON_DATABASE_URL", "postgresql://test:test@localhost/test")
    os.environ.setdefault("REDIS_URL", "redis://localhost:6379")
