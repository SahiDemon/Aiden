"""Thread-safe startup progress and greeting state for splash synchronization."""
from __future__ import annotations

import copy
import threading
from datetime import datetime
from typing import Any, Dict, List, Optional

from src.utils.websocket_broadcast import broadcast_message

_lock = threading.Lock()

_state: Dict[str, Any] = {
    "stage": "starting",
    "label": "Starting Aiden engine…",
    "progress": 8,
    "greeting": {
        "state": "idle",  # idle | speaking | done
        "text": "",
    },
    "setup_required": False,
    "missing_keys": [],
    "desktop_host": False,
    "ready": False,
    "error": None,
    "updated_at": datetime.now().isoformat(),
}


def reset_startup_state(desktop_host: bool = False) -> None:
    with _lock:
        _state.update(
            {
                "stage": "starting",
                "label": "Starting Aiden engine…",
                "progress": 8,
                "greeting": {"state": "idle", "text": ""},
                "setup_required": False,
                "missing_keys": [],
                "desktop_host": bool(desktop_host),
                "ready": False,
                "error": None,
                "updated_at": datetime.now().isoformat(),
            }
        )


def get_startup_snapshot() -> Dict[str, Any]:
    with _lock:
        return copy.deepcopy(_state)


async def set_startup_stage(
    stage: str,
    label: str,
    progress: int,
    *,
    ready: Optional[bool] = None,
    error: Optional[str] = None,
) -> Dict[str, Any]:
    with _lock:
        _state["stage"] = stage
        _state["label"] = label
        _state["progress"] = max(0, min(100, int(progress)))
        if ready is not None:
            _state["ready"] = bool(ready)
        if error is not None:
            _state["error"] = error
        _state["updated_at"] = datetime.now().isoformat()
        snapshot = copy.deepcopy(_state)
    await broadcast_message("startup_stage", snapshot)
    return snapshot


async def set_startup_greeting(state: str, text: str = "") -> Dict[str, Any]:
    payload = {
        "state": state,
        "text": text,
        "timestamp": datetime.now().isoformat(),
    }
    with _lock:
        _state["greeting"] = {"state": state, "text": text}
        if state == "speaking":
            _state["stage"] = "greeting"
            _state["label"] = "Saying hello…"
            _state["progress"] = max(_state["progress"], 92)
        elif state == "done":
            _state["stage"] = "ready"
            _state["label"] = "Ready"
            _state["progress"] = 100
            _state["ready"] = True
        _state["updated_at"] = payload["timestamp"]
    await broadcast_message("startup_greeting", payload)
    return payload


async def set_setup_required(missing_keys: List[str]) -> Dict[str, Any]:
    with _lock:
        _state["stage"] = "setup_required"
        _state["label"] = "First-time setup required"
        _state["progress"] = 100
        _state["setup_required"] = True
        _state["missing_keys"] = list(missing_keys)
        _state["greeting"] = {"state": "done", "text": "Welcome! Let's get Aiden set up."}
        _state["ready"] = True
        _state["updated_at"] = datetime.now().isoformat()
        snapshot = copy.deepcopy(_state)
    await broadcast_message("startup_stage", snapshot)
    return snapshot
