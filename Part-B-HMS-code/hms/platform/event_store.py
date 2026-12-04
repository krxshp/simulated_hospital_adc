"""M3 EventStore (platform-hiding module).

Secret: the database technology (SQLite) and the table layout.

Events are append-only: this module exports no operation that edits or
deletes an event (FR-HMS-LOG-1, NFR-COMM-1). A unique index on
(cabinet_id, seq) makes duplicate ADC messages impossible to store twice.

It also holds the list of registered cabinets.
"""
from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

from hms.platform.clock import Clock, iso, parse_iso

OK = "ok"
DUPLICATE = "DUPLICATE"


@dataclass(frozen=True)
class Event:
    id: int
    cabinet_id: str | None
    seq: int | None
    type: str
    ts: datetime
    received_at: datetime
    payload: dict


@dataclass(frozen=True)
class Cabinet:
    cabinet_id: str
    location: str


_SCHEMA = """
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    cabinet_id TEXT, seq INTEGER, type TEXT NOT NULL,
    ts TEXT NOT NULL, received_at TEXT NOT NULL, payload TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS events_cab_seq ON events(cabinet_id, seq);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS cabinets (cabinet_id TEXT PRIMARY KEY, location TEXT NOT NULL);
"""


class EventStore:
    def __init__(self, clock: Clock, path: str = ":memory:"):
        self._clock = clock
        self._db = sqlite3.connect(path, check_same_thread=False)
        self._db.executescript(_SCHEMA)
        self._db.commit()

    # ---------------------------------------------------------------- events
    def append(self, cabinet_id: str | None, seq: int | None, type_: str,
               ts: datetime, payload: dict) -> str:
        """Store one event durably. Returns OK, or DUPLICATE if (cabinet, seq) exists."""
        if seq is not None and self.has_seq(cabinet_id, seq):
            return DUPLICATE
        try:
            self._db.execute(
                "INSERT INTO events (cabinet_id, seq, type, ts, received_at, payload) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (cabinet_id, seq, type_, iso(ts), iso(self._clock.now()),
                 json.dumps(payload, default=str)),
            )
            self._db.commit()          # durable before the caller may ACK
        except sqlite3.IntegrityError:
            return DUPLICATE
        return OK

    def has_seq(self, cabinet_id: str | None, seq: int) -> bool:
        row = self._db.execute(
            "SELECT 1 FROM events WHERE cabinet_id = ? AND seq = ?", (cabinet_id, seq)
        ).fetchone()
        return row is not None

    def query(self, cabinet_id: str | None = None, start: datetime | None = None,
              end: datetime | None = None, types: Iterable[str] | None = None,
              limit: int = 1000) -> list[Event]:
        """Events matching the filter, oldest first (by event time)."""
        sql, args = "SELECT * FROM events WHERE 1=1", []
        if cabinet_id:
            sql += " AND cabinet_id = ?"
            args.append(cabinet_id)
        if start:
            sql += " AND ts >= ?"
            args.append(iso(start))
        if end:
            sql += " AND ts <= ?"
            args.append(iso(end))
        types = list(types or [])
        if types:
            sql += f" AND type IN ({','.join('?' * len(types))})"
            args.extend(types)
        sql += " ORDER BY ts, id LIMIT ?"
        args.append(limit)
        return [self._event(r) for r in self._db.execute(sql, args).fetchall()]

    @staticmethod
    def _event(r) -> Event:
        return Event(r[0], r[1], r[2], r[3], parse_iso(r[4]), parse_iso(r[5]), json.loads(r[6]))

    # -------------------------------------------------------------- cabinets
    def register_cabinet(self, cabinet_id: str, location: str) -> None:
        self._db.execute("INSERT OR REPLACE INTO cabinets VALUES (?, ?)", (cabinet_id, location))
        self._db.commit()

    def get_cabinet(self, cabinet_id: str | None) -> Cabinet | None:
        if not cabinet_id:
            return None
        r = self._db.execute("SELECT * FROM cabinets WHERE cabinet_id = ?", (cabinet_id,)).fetchone()
        return Cabinet(*r) if r else None

    def list_cabinets(self) -> list[Cabinet]:
        return [Cabinet(*r) for r in self._db.execute("SELECT * FROM cabinets ORDER BY cabinet_id")]


    def recent(self, n: int, cabinet_id: str | None = None) -> list[Event]:
        """The n most recently received events, newest first."""
        sql, args = "SELECT * FROM events", []
        if cabinet_id:
            sql += " WHERE cabinet_id = ?"
            args.append(cabinet_id)
        sql += " ORDER BY id DESC LIMIT ?"
        args.append(n)
        return [self._event(r) for r in self._db.execute(sql, args).fetchall()]
