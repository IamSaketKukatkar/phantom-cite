"""A tiny SQLite key/value cache for API responses."""

from __future__ import annotations

import json
import os
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

DEFAULT_TTL = 60 * 60 * 24 * 30  # 30 days: bibliographic metadata rarely changes


def default_cache_path() -> Path:
    env = os.environ.get("PHANTOMCITE_CACHE")
    if env:
        return Path(env)
    return Path.home() / ".cache" / "phantomcite" / "cache.sqlite3"


class Cache:
    """Thread-safe SQLite cache. ``path=":memory:"`` gives an ephemeral cache."""

    def __init__(self, path: str | Path | None = None, ttl: int = DEFAULT_TTL) -> None:
        self.ttl = ttl
        target = str(path) if path is not None else str(default_cache_path())
        if target != ":memory:":
            Path(target).parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(target, check_same_thread=False)
        self._conn.execute(
            "CREATE TABLE IF NOT EXISTS responses ("
            " key TEXT PRIMARY KEY, value TEXT NOT NULL, stored_at REAL NOT NULL)"
        )
        self._conn.commit()

    def get(self, key: str) -> Any | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT value, stored_at FROM responses WHERE key = ?", (key,)
            ).fetchone()
        if row is None:
            return None
        value, stored_at = row
        if time.time() - stored_at > self.ttl:
            return None
        return json.loads(value)

    def set(self, key: str, value: Any) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT OR REPLACE INTO responses (key, value, stored_at) VALUES (?, ?, ?)",
                (key, json.dumps(value), time.time()),
            )
            self._conn.commit()

    def __len__(self) -> int:
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM responses").fetchone()[0]

    def close(self) -> None:
        with self._lock:
            self._conn.close()
