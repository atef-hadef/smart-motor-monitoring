"""Small historian on SQLite: time series plus an alarm journal."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    time REAL NOT NULL, state INTEGER NOT NULL, trip INTEGER NOT NULL,
    speed REAL, current REAL, temperature REAL, ambient REAL, vibration REAL,
    score REAL, anomaly INTEGER NOT NULL DEFAULT 0
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY,
    ts TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    time REAL NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL
);
"""
COLUMNS = (
    "time", "state", "trip", "speed", "current", "temperature", "ambient", "vibration",
    "score", "anomaly",
)  # fmt: skip


class Historian:
    def __init__(self, path: Path | str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=10)
        self.db.execute("PRAGMA journal_mode=WAL")  # the dashboard reads while we write
        self.db.executescript(SCHEMA)

    def add_sample(self, sample: dict) -> None:
        marks = ",".join("?" * len(COLUMNS))
        with self.db:
            self.db.execute(
                f"INSERT INTO samples ({','.join(COLUMNS)}) VALUES ({marks})",
                [sample[c] for c in COLUMNS],
            )

    def add_event(self, time: float, kind: str, message: str) -> None:
        with self.db:
            self.db.execute(
                "INSERT INTO events (time, kind, message) VALUES (?,?,?)", (time, kind, message)
            )

    def samples(self, limit: int = 3600) -> pd.DataFrame:
        query = "SELECT * FROM (SELECT * FROM samples ORDER BY id DESC LIMIT ?) ORDER BY id"
        return pd.read_sql_query(query, self.db, params=(limit,))

    def events(self, limit: int = 50) -> pd.DataFrame:
        return pd.read_sql_query(
            "SELECT * FROM events ORDER BY id DESC LIMIT ?", self.db, params=(limit,)
        )

    def close(self) -> None:
        self.db.close()
