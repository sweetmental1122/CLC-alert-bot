from __future__ import annotations

import sqlite3
import time
from pathlib import Path


class SeenStore:
    """Remembers which projects were already handled, across restarts."""

    def __init__(self, path: str | Path):
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(str(path))
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS seen (key TEXT PRIMARY KEY, platform TEXT, first_seen REAL, notified INTEGER)"
        )
        self.db.commit()

    def has(self, key: str) -> bool:
        return self.db.execute("SELECT 1 FROM seen WHERE key=?", (key,)).fetchone() is not None

    def add(self, key: str, platform: str, notified: bool) -> None:
        self.db.execute(
            "INSERT OR IGNORE INTO seen VALUES (?,?,?,?)", (key, platform, time.time(), int(notified))
        )
        self.db.commit()

    def was_notified(self, key: str) -> bool:
        row = self.db.execute("SELECT notified FROM seen WHERE key=?", (key,)).fetchone()
        return bool(row and row[0])

    def mark_notified(self, key: str, platform: str) -> None:
        self.db.execute(
            "INSERT INTO seen VALUES (?,?,?,1) ON CONFLICT(key) DO UPDATE SET notified=1",
            (key, platform, time.time()),
        )
        self.db.commit()

    def count(self, platform: str) -> int:
        return self.db.execute("SELECT COUNT(*) FROM seen WHERE platform=?", (platform,)).fetchone()[0]

    def prune(self, days: int = 60) -> None:
        self.db.execute("DELETE FROM seen WHERE first_seen < ?", (time.time() - days * 86400,))
        self.db.commit()
