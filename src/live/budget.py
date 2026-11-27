"""Usage metering and daily budget for Live mode."""
from __future__ import annotations

import json
import threading
from datetime import date
from pathlib import Path
from typing import Any, Dict, Optional

from src.utils.logger import get_logger

logger = get_logger(__name__)

_DEFAULT_FILE = Path(__file__).resolve().parent.parent / "temp" / "live_usage.json"
_file_lock = threading.Lock()


def _modality(value: Any) -> str:
    name = getattr(value, "name", None) or str(value or "")
    return name.split(".")[-1].upper()


class DailyBudget:
    """Persists today's Live spend so the cap survives restarts."""

    def __init__(self, limit_usd: float, path: Optional[Path] = None) -> None:
        self.limit_usd = float(limit_usd)
        self.path = Path(path) if path else _DEFAULT_FILE

    def _read(self) -> Dict[str, Any]:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
            if data.get("date") == date.today().isoformat():
                return data
        except Exception:
            pass
        return {"date": date.today().isoformat(), "usd": 0.0}

    def spent(self) -> float:
        with _file_lock:
            return float(self._read().get("usd", 0.0))

    def add(self, usd: float) -> float:
        if usd <= 0:
            return self.spent()
        with _file_lock:
            data = self._read()
            data["usd"] = float(data.get("usd", 0.0)) + usd
            try:
                self.path.parent.mkdir(parents=True, exist_ok=True)
                self.path.write_text(json.dumps(data), encoding="utf-8")
            except Exception as exc:
                logger.warning("Could not persist Live usage: %s", exc)
            return data["usd"]

    def remaining(self) -> float:
        return max(0.0, self.limit_usd - self.spent())


class UsageMeter:
    """Accumulates per-turn ``usage_metadata`` into tokens and an estimated cost.

    Live reports usage once per generation (prompt tokens include re-read
    context), and each report is billable, so reports are summed.
    """

    def __init__(self, live_settings: Any, budget: Optional[DailyBudget] = None) -> None:
        self.prices = {
            "audio_in": live_settings.price_audio_in_per_m,
            "audio_out": live_settings.price_audio_out_per_m,
            "text_in": live_settings.price_text_in_per_m,
            "text_out": live_settings.price_text_out_per_m,
        }
        self.budget = budget
        self.tokens = {"audio_in": 0, "audio_out": 0, "text_in": 0, "text_out": 0}
        self.cost_usd = 0.0

    def add(self, usage: Any) -> float:
        """Add one usage report; returns the cost it added."""
        if usage is None:
            return 0.0
        added = 0.0
        for details, suffix in (
            (getattr(usage, "prompt_tokens_details", None), "in"),
            (getattr(usage, "response_tokens_details", None), "out"),
        ):
            for item in details or []:
                modality = _modality(getattr(item, "modality", ""))
                count = int(getattr(item, "token_count", 0) or 0)
                kind = "audio" if modality == "AUDIO" else "text"
                key = f"{kind}_{suffix}"
                self.tokens[key] += count
                added += count * self.prices[key] / 1_000_000
        # No per-modality detail (or extra billable counts): bill the totals at the audio rates.
        if not getattr(usage, "prompt_tokens_details", None) and getattr(usage, "prompt_token_count", None):
            self.tokens["audio_in"] += int(usage.prompt_token_count)
            added += int(usage.prompt_token_count) * self.prices["audio_in"] / 1_000_000
        if not getattr(usage, "response_tokens_details", None) and getattr(usage, "response_token_count", None):
            self.tokens["audio_out"] += int(usage.response_token_count)
            added += int(usage.response_token_count) * self.prices["audio_out"] / 1_000_000
        for extra, key in (("thoughts_token_count", "text_out"), ("tool_use_prompt_token_count", "text_in")):
            count = getattr(usage, extra, None)
            if isinstance(count, int) and count > 0:
                self.tokens[key] += count
                added += count * self.prices[key] / 1_000_000
        self.cost_usd += added
        if self.budget:
            self.budget.add(added)
        return added

    def snapshot(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"tokens": dict(self.tokens), "cost_usd": round(self.cost_usd, 5)}
        if self.budget:
            out["day_spent_usd"] = round(self.budget.spent(), 4)
            out["day_limit_usd"] = self.budget.limit_usd
        return out
