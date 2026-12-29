"""Historian and maintenance records on SQLite."""

from __future__ import annotations

import sqlite3
from pathlib import Path

import pandas as pd

NOW = "strftime('%Y-%m-%dT%H:%M:%SZ','now')"
SCHEMA = f"""
CREATE TABLE IF NOT EXISTS samples (
    id INTEGER PRIMARY KEY, machine TEXT NOT NULL, time REAL NOT NULL,
    state INTEGER NOT NULL, trip INTEGER NOT NULL,
    speed REAL, current REAL, temperature REAL, ambient REAL, vibration REAL, unbalance REAL,
    score REAL, anomaly INTEGER NOT NULL, minutes_left REAL
);
CREATE INDEX IF NOT EXISTS samples_machine ON samples (machine, id);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY, ts TEXT NOT NULL DEFAULT ({NOW}),
    machine TEXT NOT NULL, time REAL NOT NULL, kind TEXT NOT NULL, message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS work_orders (
    id INTEGER PRIMARY KEY, opened TEXT NOT NULL DEFAULT ({NOW}), closed TEXT,
    machine TEXT NOT NULL, time REAL NOT NULL, fault TEXT NOT NULL, evidence TEXT NOT NULL,
    priority INTEGER NOT NULL, minutes_left REAL, tripped INTEGER NOT NULL,
    cost REAL NOT NULL,
    status TEXT NOT NULL DEFAULT 'open'
        CHECK (status IN ('open', 'in_progress', 'done', 'false_alarm'))
);
CREATE UNIQUE INDEX IF NOT EXISTS one_active_order
    ON work_orders (machine) WHERE status IN ('open', 'in_progress');
"""
COLUMNS = (
    "machine", "time", "state", "trip", "speed", "current", "temperature", "ambient",
    "vibration", "unbalance", "score", "anomaly", "minutes_left",
)  # fmt: skip
ACTIVE = "status IN ('open', 'in_progress')"
KEEP = 20_000  # samples per machine


class Historian:
    """Writes are grouped: the caller commits once per acquisition cycle."""

    def __init__(self, path: Path | str) -> None:
        Path(path).parent.mkdir(parents=True, exist_ok=True)
        self.db = sqlite3.connect(path, timeout=10)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")  # the dashboard reads while we write
        self.db.executescript(SCHEMA)

    def commit(self) -> None:
        self.db.commit()

    def close(self) -> None:
        self.db.close()

    def _frame(self, query: str, params: tuple = ()) -> pd.DataFrame:
        cur = self.db.execute(query, params)
        return pd.DataFrame([tuple(r) for r in cur], columns=[c[0] for c in cur.description])

    # --- samples and events ---
    def add_sample(self, sample: dict) -> None:
        marks = ",".join("?" * len(COLUMNS))
        self.db.execute(
            f"INSERT INTO samples ({','.join(COLUMNS)}) VALUES ({marks})",
            [sample[c] for c in COLUMNS],
        )

    def prune(self, machine: str, keep: int = KEEP) -> None:
        self.db.execute(
            "DELETE FROM samples WHERE machine = ? AND id <= (SELECT id FROM samples"
            " WHERE machine = ? ORDER BY id DESC LIMIT 1 OFFSET ?)",
            (machine, machine, keep),
        )

    def samples(self, machine: str, limit: int = 3600) -> pd.DataFrame:
        query = "SELECT * FROM (SELECT * FROM samples WHERE machine=? ORDER BY id DESC LIMIT ?)"
        return self._frame(query + " ORDER BY id", (machine, limit))

    def latest(self) -> pd.DataFrame:
        """Last sample of every machine."""
        return self._frame(
            "SELECT * FROM samples WHERE id IN (SELECT MAX(id) FROM samples GROUP BY machine)"
        )

    def add_event(self, machine: str, time: float, kind: str, message: str) -> None:
        self.db.execute(
            "INSERT INTO events (machine, time, kind, message) VALUES (?,?,?,?)",
            (machine, time, kind, message),
        )

    def events(self, machine: str, limit: int = 30) -> pd.DataFrame:
        return self._frame(
            "SELECT * FROM events WHERE machine=? ORDER BY id DESC LIMIT ?", (machine, limit)
        )

    # --- work orders ---
    def active_order(self, machine: str) -> dict | None:
        row = self.db.execute(
            f"SELECT * FROM work_orders WHERE machine=? AND {ACTIVE}", (machine,)
        ).fetchone()
        return dict(row) if row else None

    def open_order(self, order: dict) -> None:
        cols = ("machine", "time", "fault", "evidence", "priority", "minutes_left", "tripped", "cost")
        self.db.execute(
            f"INSERT OR IGNORE INTO work_orders ({','.join(cols)}) VALUES ({','.join('?' * 8)})",
            [order[c] for c in cols],
        )

    def refresh_order(self, order_id: int, **fields) -> None:
        allowed = {"fault", "evidence", "priority", "minutes_left", "tripped"}
        if not fields.keys() <= allowed:
            raise ValueError("field cannot be refreshed")
        sets = ",".join(f"{k}=?" for k in fields)
        self.db.execute(
            f"UPDATE work_orders SET {sets} WHERE id=? AND {ACTIVE}", (*fields.values(), order_id)
        )

    def set_status(self, order_id: int, status: str) -> None:
        closed = NOW if status in ("done", "false_alarm") else "NULL"
        with self.db:
            self.db.execute(
                f"UPDATE work_orders SET status=?, closed={closed} WHERE id=? AND {ACTIVE}",
                (status, order_id),
            )

    def orders(self, active: bool) -> pd.DataFrame:
        where = ACTIVE if active else f"NOT {ACTIVE}"
        order = "priority, cost DESC" if active else "id DESC LIMIT 50"
        return self._frame(f"SELECT * FROM work_orders WHERE {where} ORDER BY {order}")

    def summary(self) -> dict:
        """Savings only count repairs confirmed by a technician before any breakdown."""
        row = self.db.execute(
            f"""SELECT COALESCE(SUM({ACTIVE}), 0) AS active,
                COALESCE(SUM(CASE WHEN {ACTIVE} AND tripped=0 THEN cost END), 0) AS at_stake,
                COALESCE(SUM(CASE WHEN status='done' AND tripped=0 THEN cost END), 0) AS saved,
                COALESCE(SUM(status='done'), 0) AS confirmed,
                COALESCE(SUM(status='false_alarm'), 0) AS false_alarms
            FROM work_orders"""
        ).fetchone()
        return dict(row)
