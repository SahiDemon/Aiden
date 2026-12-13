"""What Aiden has actually been doing, so the planner can see it.

Every command of a request is recorded as it waits, runs and finishes. Unlike
the chat history, this also covers requests the user interrupted.
"""

from __future__ import annotations

import time
from collections import deque
from contextvars import ContextVar
from typing import Any, Deque, Dict, List

# The words of the request whose commands are running.
current_request: ContextVar[str] = ContextVar("current_request", default="")

KEEP_SECONDS = 15 * 60
_entries: Deque[Dict[str, Any]] = deque(maxlen=20)

_DETAIL_KEYS = ("action", "name", "target", "operation", "query", "volume", "level")


def describe(command: Any) -> str:
    if not isinstance(command, dict):
        return "unknown command"
    params = command.get("params") if isinstance(command.get("params"), dict) else {}
    words = [str(command.get("type") or "command")]
    words += [f"{key}={params[key]}" for key in _DETAIL_KEYS if params.get(key) not in (None, "")]
    inner = params.get("command")
    if isinstance(inner, dict):
        words.append(f"then {describe(inner)}")
    steps = params.get("commands")
    if isinstance(steps, list):
        words.append("then " + "; ".join(describe(step) for step in steps))
    if params.get("duration_seconds"):
        words.append(f"after {params['duration_seconds']} seconds")
    return " ".join(words)


def add(command: Any) -> Dict[str, Any]:
    entry = {"request": current_request.get(), "what": describe(command), "status": "waiting",
             "detail": "", "at": time.time()}
    _entries.append(entry)
    return entry


def mark(entry: Dict[str, Any], status: str, detail: Any = "") -> None:
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("error") or ""
    entry.update(status=status, detail=str(detail or "")[:160], at=time.time())


def recent() -> List[Dict[str, Any]]:
    cutoff = time.time() - KEEP_SECONDS
    return [e for e in _entries if e["at"] >= cutoff or e["status"] in ("waiting", "running")]


def clear() -> None:
    _entries.clear()


def summary() -> str:
    """Lines for the planner, oldest first. Empty when nothing happened recently."""
    lines = []
    now = time.time()
    for entry in recent():
        age = int(now - entry["at"])
        line = f"- {entry['what']}: {entry['status'].upper()}"
        if entry["detail"]:
            line += f" ({entry['detail']})"
        line += f", {age}s ago"
        if entry["request"]:
            line += f', asked as "{entry["request"][:100]}"'
        lines.append(line)
    return "\n".join(lines)
