"""Hold dangerous commands from remote clients until the user approves them.

Requests that reach the API from anywhere except direct loopback (Cloudflare Tunnel,
Tailscale, shared token) are "remote". Safe commands still run straight away so the phone
stays useful. Commands that can hurt (power actions, killing programs, shell, quitting
Aiden) are parked here and only run when the user presses Confirm on their screen.

The parked command is stored server-side and executed exactly as stored, so a client
cannot change what gets approved. Each confirmation works once and expires.
"""
from __future__ import annotations

import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple

from src.utils.logger import get_logger

logger = get_logger(__name__)

CONFIRM_TTL_SECONDS = 120.0  # long enough to unlock a phone and read the prompt
MAX_PENDING = 20

# The assistant's own "search Google" fallback is a plain URL open, so it needs no prompt.
_SEARCH_FALLBACK = re.compile(r'start "" "https://www\.google\.com/search\?q=[A-Za-z0-9%+._~-]*"')


def is_local_origin(origin: Optional[str]) -> bool:
    """Only an explicit direct-loopback request is trusted. Unknown counts as remote."""
    return origin == "local"


def danger_summary(command: Dict[str, Any]) -> Optional[str]:
    """What the user would be approving, or None if the command is safe to run unprompted."""
    params = command.get("params") if isinstance(command, dict) else None
    if (
        isinstance(command, dict)
        and command.get("type") == "shell_command"
        and isinstance(params, dict)
        and _SEARCH_FALLBACK.fullmatch(str(params.get("command", "")))
    ):
        return None
    try:
        from src.live.tools import requires_confirmation

        return requires_confirmation(command)
    except Exception as exc:  # fail closed: if we cannot classify it, ask
        logger.warning("Could not classify command for confirmation, holding it: %s", exc)
        return "run an action I could not classify"


def split_commands(commands: List[Dict[str, Any]]) -> Tuple[List[Dict[str, Any]], List[Tuple[Dict[str, Any], str]]]:
    """Return (commands safe to run now, [(command, summary)] that need confirmation)."""
    safe: List[Dict[str, Any]] = []
    held: List[Tuple[Dict[str, Any], str]] = []
    for command in commands:
        summary = danger_summary(command)
        if summary:
            held.append((command, summary))
        else:
            safe.append(command)
    return safe, held


@dataclass
class PendingConfirmation:
    id: str
    commands: List[Dict[str, Any]]
    summaries: List[str]
    created: float
    ttl: float = CONFIRM_TTL_SECONDS
    _clock: Callable[[], float] = field(default=time.monotonic, repr=False)

    @property
    def summary(self) -> str:
        return "; ".join(self.summaries)

    def remaining(self) -> float:
        return max(0.0, self.ttl - (self._clock() - self.created))

    def expired(self) -> bool:
        return self.remaining() <= 0

    def public(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "summary": self.summary,
            "summaries": list(self.summaries),
            "ttl": round(self.remaining(), 1),
        }


class RemoteConfirmations:
    def __init__(self, ttl: float = CONFIRM_TTL_SECONDS, clock: Callable[[], float] = time.monotonic) -> None:
        self._ttl = ttl
        self._clock = clock
        self._pending: Dict[str, PendingConfirmation] = {}

    def _purge(self) -> None:
        for key in [k for k, v in self._pending.items() if v.expired()]:
            self._pending.pop(key, None)

    def add(self, held: List[Tuple[Dict[str, Any], str]]) -> PendingConfirmation:
        self._purge()
        while len(self._pending) >= MAX_PENDING:  # drop the oldest rather than grow without bound
            self._pending.pop(next(iter(self._pending)), None)
        pending = PendingConfirmation(
            id=uuid.uuid4().hex[:12],
            commands=[command for command, _ in held],
            summaries=[summary for _, summary in held],
            created=self._clock(),
            ttl=self._ttl,
            _clock=self._clock,
        )
        self._pending[pending.id] = pending
        logger.warning("Held for confirmation (%s): %s", pending.id, pending.summary)
        return pending

    def pending(self) -> List[Dict[str, Any]]:
        self._purge()
        return [item.public() for item in self._pending.values()]

    def peek(self, confirmation_id: str) -> Optional[PendingConfirmation]:
        self._purge()
        return self._pending.get(confirmation_id)

    def pop(self, confirmation_id: str) -> Optional[PendingConfirmation]:
        """Single use: whatever happens next, this id cannot be approved again."""
        self._purge()
        return self._pending.pop(confirmation_id, None)


_store: Optional[RemoteConfirmations] = None


def get_remote_confirmations() -> RemoteConfirmations:
    global _store
    if _store is None:
        _store = RemoteConfirmations()
    return _store
