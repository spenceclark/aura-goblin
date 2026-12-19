"""Atomic daily reservations. All methods run inside the caller's SQLite write transaction."""

import hashlib
import math
import os
import sqlite3
import time
from dataclasses import dataclass
from decimal import Decimal

from .inference import MODEL, PRICE_PER_MILLION, RESERVE, Result
from .workspace import View

SCHEMA = """
CREATE TABLE IF NOT EXISTS charges (
    id INTEGER PRIMARY KEY, day INTEGER NOT NULL, visitor TEXT NOT NULL,
    tokens INTEGER NOT NULL, micros INTEGER NOT NULL, settled INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS daily ON charges(day,visitor);
CREATE TABLE IF NOT EXISTS flights (
    session TEXT PRIMARY KEY REFERENCES sessions(id) ON DELETE CASCADE,
    charge INTEGER NOT NULL, expires REAL NOT NULL
);
"""
MAX_MICROS = RESERVE * PRICE_PER_MILLION


def day() -> int:
    return int(time.time() // 86400)


def visitor(owner: str) -> str:
    return hashlib.sha256(owner.encode()).hexdigest()


@dataclass(frozen=True)
class Budget:
    tokens: int
    micros: int

    @classmethod
    def from_env(cls) -> Budget:
        return cls(
            int(os.getenv("AURAGOBLIN_DAILY_TOKENS", "30000")),
            int(Decimal(os.getenv("AURAGOBLIN_DAILY_USD", "2")) * 1_000_000),
        )

    def balance(self, db: sqlite3.Connection, owner: str, today: int) -> tuple[int, bool]:
        used, spent = db.execute(
            """SELECT COALESCE(SUM(CASE WHEN visitor=? THEN tokens ELSE 0 END),0),
            COALESCE(SUM(micros),0) FROM charges WHERE day=?""",
            (visitor(owner), today),
        ).fetchone()
        left = max(0, self.tokens - used)
        return left, left >= RESERVE and spent + MAX_MICROS <= self.micros

    def annotate(self, db: sqlite3.Connection, owner: str, view: View) -> View:
        view.model = MODEL
        view.remaining, view.available = self.balance(db, owner, day())
        return view

    def reserve(self, db: sqlite3.Connection, owner: str, sid: str) -> int | None:
        today = day()
        if not self.balance(db, owner, today)[1]:
            return None
        charge = db.execute(
            "INSERT INTO charges(day,visitor,tokens,micros) VALUES(?,?,?,?)",
            (today, visitor(owner), RESERVE, MAX_MICROS),
        ).lastrowid
        assert charge is not None
        db.execute("INSERT OR REPLACE INTO flights VALUES(?,?,?)", (sid, charge, time.time() + 60))
        return charge

    @staticmethod
    def finish(db: sqlite3.Connection, charge: int, result: Result | None) -> None:
        db.execute("DELETE FROM flights WHERE charge=?", (charge,))
        if (
            result is None
            or result.cost is None
            or not result.cost.is_finite()
            or result.cost < 0
            or result.tokens <= 0
        ):
            return  # Unknown cost or usage stays reserved for the rest of this UTC day.
        micros = math.ceil(result.cost * 1_000_000)
        db.execute(
            "UPDATE charges SET tokens=?,micros=?,settled=1 WHERE id=?",
            (result.tokens, micros, charge),
        )
