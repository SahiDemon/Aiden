"""Bounded local inbox and persistent, global notification budget."""
from __future__ import annotations

import json
import sqlite3
import time
from pathlib import Path
from typing import Callable

from .core import Call


class Inbox:
    def __init__(self, path: Path, clock: Callable[[], float] = time.time):
        path.parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock
        self.db = sqlite3.connect(path, timeout=5)
        self.db.execute("PRAGMA secure_delete=ON")
        self.db.executescript("""
            CREATE TABLE IF NOT EXISTS calls (
                id TEXT PRIMARY KEY, created REAL NOT NULL,
                summary TEXT NOT NULL, transcript TEXT NOT NULL, recording BLOB
            );
            CREATE TABLE IF NOT EXISTS alerts (id TEXT PRIMARY KEY, created REAL NOT NULL);
        """)
        self.prune()

    def close(self) -> None:
        self.db.close()

    def prune(self) -> None:
        with self.db:
            self.db.execute("DELETE FROM calls WHERE created < ?", (self.clock() - 7 * 86400,))
            self.db.execute("DELETE FROM calls WHERE id NOT IN (SELECT id FROM calls ORDER BY created DESC LIMIT 100)")
            # Keep the rolling budget across restarts, with only a bounded history.
            self.db.execute("DELETE FROM alerts WHERE created < ?", (self.clock() - 86400,))

    def reserve_alert(self, call_id: str) -> bool:
        # A transaction makes the limit global across concurrent local processes.
        self.db.execute("BEGIN IMMEDIATE")
        try:
            if self.db.execute("SELECT 1 FROM alerts WHERE id = ?", (call_id,)).fetchone():
                self.db.commit()
                return False
            count = self.db.execute("SELECT count(*) FROM alerts WHERE created >= ?", (self.clock() - 600,)).fetchone()[0]
            if count >= 3:
                self.db.commit()
                return False
            self.db.execute("INSERT INTO alerts VALUES (?, ?)", (call_id, self.clock()))
            self.db.commit()
            return True
        except BaseException:
            self.db.rollback()
            raise

    def save(self, call: Call, recording: bytes | None = None) -> bool:
        if not call.text_consent:
            return False
        if recording is not None and len(recording) > 6_000_000:
            raise ValueError("Recording exceeds the three-minute audio budget")
        with self.db:
            self.db.execute("INSERT OR REPLACE INTO calls VALUES (?, ?, ?, ?, ?)", (
                call.call_id, self.clock(), json.dumps(call.summary(), ensure_ascii=False),
                json.dumps(call.transcript, ensure_ascii=False), recording if call.recording_consent else None,
            ))
        self.prune()
        return True

    def list_calls(self) -> list[dict]:
        self.prune()
        return [json.loads(row[0]) for row in self.db.execute("SELECT summary FROM calls ORDER BY created DESC")]

    def delete(self, call_id: str) -> bool:
        with self.db:
            result = self.db.execute("DELETE FROM calls WHERE id = ?", (call_id,))
        # Keep anonymous rate-limit entries so deletion cannot bypass alert limits.
        return result.rowcount > 0
