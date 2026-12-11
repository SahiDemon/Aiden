"""A small on-disk copy of spoken audio, in front of Redis.

Redis is a remote server: its first call after connecting is slow, it can time out or drop the connection,
and a clip is only ever needed on this PC. Reading a clip from disk takes a millisecond and never fails
because of the network, so the welcome voice and other repeated lines play at once. Redis stays as the
second tier (and the place the clip is rebuilt from if the folder is cleared).
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import List, Optional, Tuple

from src.utils.logger import get_logger
from src.utils.paths import data_path

logger = get_logger(__name__)

MAX_BYTES = 400 * 1024 * 1024  # keep the folder under this size
MAX_AGE_SECONDS = 30 * 24 * 3600  # drop clips nobody has played for a month


class TtsDiskCache:
    def __init__(self, root: Optional[Path] = None):
        self.root = Path(root) if root is not None else data_path("cache", "tts")
        self._pruned = False

    def _paths(self, key: str) -> Tuple[Path, Path]:
        name = hashlib.sha256(key.encode("utf-8")).hexdigest()
        return self.root / f"{name}.wav", self.root / f"{name}.json"

    def get(self, key: str) -> Optional[Tuple[bytes, Optional[List[dict]]]]:
        audio_path, words_path = self._paths(key)
        try:
            audio = audio_path.read_bytes()
        except OSError:
            return None
        if not audio:
            return None
        words = None
        try:
            parsed = json.loads(words_path.read_text(encoding="utf-8"))
            if isinstance(parsed, list):
                words = parsed
        except (OSError, ValueError):
            words = None
        try:
            os.utime(audio_path, None)  # remember it was used, so pruning keeps what is played
        except OSError:
            pass
        return audio, words

    def put(self, key: str, audio: bytes, words: Optional[List[dict]] = None) -> bool:
        if not audio:
            return False
        audio_path, words_path = self._paths(key)
        try:
            self.root.mkdir(parents=True, exist_ok=True)
            tmp = audio_path.with_suffix(".tmp")
            tmp.write_bytes(audio)
            os.replace(tmp, audio_path)  # a half-written clip is never visible
            if words:
                words_path.write_text(json.dumps(words), encoding="utf-8")
        except OSError as exc:
            logger.debug("TTS disk cache write failed (non-critical): %s", exc)
            return False
        if not self._pruned:
            self._pruned = True
            self.prune()
        return True

    def prune(self) -> None:
        """Remove old clips, then the least recently played until the folder fits."""
        try:
            entries = []
            now = time.time()
            for path in self.root.glob("*.wav"):
                stat = path.stat()
                entries.append((stat.st_mtime, stat.st_size, path))
            total = sum(size for _, size, _ in entries)
            for mtime, size, path in sorted(entries):
                if total <= MAX_BYTES and now - mtime <= MAX_AGE_SECONDS:
                    break
                path.unlink(missing_ok=True)
                path.with_suffix(".json").unlink(missing_ok=True)
                total -= size
        except OSError as exc:
            logger.debug("TTS disk cache prune skipped: %s", exc)
