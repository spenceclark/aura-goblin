"""Atomic daily reservations. All methods run inside the caller's SQLite write transaction."""

import hashlib
import math
import os
import sqlite3
import time
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

from .inference import FOLLOWUP, MODEL, PRICE_PER_MILLION, RESERVE, Billable
from .workspace import Allowance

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
    def from_env(cls, database: Path | None = None) -> Budget:
        tokens = os.getenv("AURAGOBLIN_DAILY_TOKENS")
        local = Path(".local/daily_tokens")
        if (
            tokens is None
            and database is not None
            and database.parent.resolve() == local.parent.resolve()
            and local.is_file()
        ):
            tokens = local.read_text(encoding="utf-8-sig").strip()
        return cls(
            int(tokens) if tokens is not None else 30000,
            int(Decimal(os.getenv("AURAGOBLIN_DAILY_USD", "2")) * 1_000_000),
        )

    def balance(
        self, db: sqlite3.Connection, owner: str, today: int, needed: int = RESERVE
    ) -> tuple[int, bool]:
        used, spent = db.execute(
            """SELECT COALESCE(SUM(CASE WHEN visitor=? THEN tokens ELSE 0 END),0),
            COALESCE(SUM(micros),0) FROM charges WHERE day=?""",
            (visitor(owner), today),
        ).fetchone()
        left = max(0, self.tokens - used)
        return left, left >= needed and spent + needed * PRICE_PER_MILLION <= self.micros

    def extend(self, db: sqlite3.Connection, owner: str, sid: str, charge: int) -> bool:
        """Reserve a single follow-up for discovery or for validation repair."""
        today = day()
        if not self.balance(db, owner, today, FOLLOWUP)[1]:
            return False
        return bool(
            db.execute(
                """UPDATE charges SET tokens=tokens+?, micros=micros+?
            WHERE id=? AND day=? AND visitor=? AND settled=0 AND tokens=?
            AND EXISTS(SELECT 1 FROM flights WHERE session=? AND charge=? AND expires>?)""",
                (
                    FOLLOWUP,
                    FOLLOWUP * PRICE_PER_MILLION,
                    charge,
                    today,
                    visitor(owner),
                    RESERVE,
                    sid,
                    charge,
                    time.time(),
                ),
            ).rowcount
        )

    def allowance(self, db: sqlite3.Connection, owner: str) -> Allowance:
        today = day()
        left, available = self.balance(db, owner, today)
        return Allowance(
            model=MODEL,
            remaining=left,
            available=available,
            required_tokens=RESERVE,
            credit_limit=None if available else "visitor" if left < RESERVE else "shared",
            resets_at=(today + 1) * 86400,
        )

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
    def finish(db: sqlite3.Connection, charge: int, result: Billable | None) -> None:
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
