"""Append-only audit trail for remote activity (one JSON object per line).

Kept separate from the debug log so it stays short enough to read: who reached the API
from outside the PC, what they asked for, what was held, approved or refused.
Message text is truncated and never includes credentials.
"""
from __future__ import annotations

import json
import threading
import time
from logging.handlers import RotatingFileHandler
import logging
from pathlib import Path
from typing import Any, Optional

_lock = threading.Lock()
_logger: Optional[logging.Logger] = None


def _get_logger() -> logging.Logger:
    global _logger
    if _logger is None:
        from src.utils.paths import user_data_dir

        path = Path(user_data_dir()) / "logs" / "remote_audit.jsonl"
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=2_000_000, backupCount=3, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(message)s"))
        logger = logging.getLogger("aiden.remote_audit")
        logger.setLevel(logging.INFO)
        logger.propagate = False
        logger.addHandler(handler)
        _logger = logger
    return _logger


def recent(limit: int = 30) -> list:
    """Newest-first entries from the audit file (only the tail is read)."""
    from src.utils.paths import user_data_dir

    path = Path(user_data_dir()) / "logs" / "remote_audit.jsonl"
    try:
        with path.open("rb") as handle:
            handle.seek(0, 2)
            size = handle.tell()
            handle.seek(max(0, size - 200_000))
            tail = handle.read().decode("utf-8", errors="replace").splitlines()
    except FileNotFoundError:
        return []
    entries = []
    for line in reversed(tail):
        try:
            entries.append(json.loads(line))
        except ValueError:
            continue  # a partial first line from the seek, or damage
        if len(entries) >= limit:
            break
    return entries


def clear() -> int:
    """Erase the audit trail (current file and rotated backups). Returns how many files were emptied."""
    from src.utils.paths import user_data_dir

    base = Path(user_data_dir()) / "logs" / "remote_audit.jsonl"
    cleared = 0
    with _lock:
        if _logger is not None:
            for handler in _logger.handlers:
                stream = getattr(handler, "stream", None)
                if stream is not None:
                    handler.acquire()
                    try:
                        stream.flush()
                        stream.seek(0)
                        stream.truncate()
                    finally:
                        handler.release()
        for path in [base, *(base.with_name(f"{base.name}.{n}") for n in range(1, 4))]:
            try:
                if path == base:
                    if path.exists():
                        with path.open("r+b") as handle:
                            handle.truncate(0)
                        cleared += 1
                else:
                    path.unlink()
                    cleared += 1
            except OSError:
                pass
    return cleared


def audit(event: str, **fields: Any) -> None:
    """Record one event. Never raises: auditing must not break a request."""
    try:
        for key, value in list(fields.items()):
            if isinstance(value, str) and len(value) > 200:
                fields[key] = value[:200] + "..."
        record = {"time": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "event": event, **fields}
        with _lock:
            _get_logger().info(json.dumps(record, ensure_ascii=False, default=str))
    except Exception:
        pass
