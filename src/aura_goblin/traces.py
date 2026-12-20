"""Assisted turn telemetry and a separate opt-in local review queue."""

import argparse
import hashlib
import json
import os
import secrets
import sqlite3
import sys
import time
from collections import Counter
from contextlib import closing
from http.client import HTTPConnection, HTTPException, HTTPSConnection
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, ValidationError, field_validator

from . import catalogue, inference, monitoring
from .agent_tracing import AgentTrace
from .compatibility import PACK
from .validation import TurnId
from .workspace import Input, Turn, blocked_input

SCHEMA = (
    """
CREATE TABLE IF NOT EXISTS assisted_traces (
    trace_id TEXT PRIMARY KEY,
    session TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    turn_id TEXT NOT NULL,
    started INTEGER NOT NULL, ended INTEGER NOT NULL,
    model TEXT NOT NULL, pack TEXT NOT NULL, catalogue TEXT NOT NULL, instructions TEXT NOT NULL,
    outcome TEXT NOT NULL, requests INTEGER, tokens INTEGER, usd TEXT,
    reason TEXT, flagged INTEGER, pending INTEGER NOT NULL,
    UNIQUE(session, turn_id)
);
CREATE INDEX IF NOT EXISTS last_trace ON assisted_traces(session, ended DESC);
CREATE INDEX IF NOT EXISTS queued ON assisted_traces(ended) WHERE pending > 0;
CREATE TABLE IF NOT EXISTS review_samples (
    trace_id TEXT PRIMARY KEY REFERENCES assisted_traces(trace_id) ON DELETE CASCADE,
    request TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS assisted_repairs (
    trace_id TEXT PRIMARY KEY REFERENCES assisted_traces(trace_id) ON DELETE CASCADE
);
"""
    + monitoring.SCHEMA
)

ENDPOINT = "AURAGOBLIN_OTLP_TRACES_URL"
SUCCESS = ("propose", "ask", "explain")
TURN, FLAG = 1, 2  # Independent queue bits. A report can arrive after its turn was sent.


class Feedback(Input):
    turn_id: TurnId
    reason: Literal["wrong_result", "misunderstood", "missing_feature", "error", "other"]


def _reviewable(text: str) -> bool:
    """Reject a whole sample on a warning sign. Reviewers must still anonymise it."""
    folded = "".join(text.casefold().split())
    sensitive = (
        "@",
        "://",
        "www.",
        "sk-",
        "api_key",
        "apikey",
        "token",
        "password",
        "secret",
        "bearer",
        "cookie",
        "authorization",
        "privatekey",
        "```",
    )
    return (
        text.isprintable()
        and bool(folded)
        and not blocked_input(text)
        and not any(marker in folded for marker in sensitive)
        and all(len(word) <= 40 for word in text.split())
    )


def capture(turn: Turn, *, local: bool) -> AgentTrace | None:
    if not turn.assisted or not monitoring.destination():
        return None
    if local or (turn.share and turn.share_langsmith and _reviewable(turn.text)):
        return AgentTrace(local=local)
    return None


def record(
    db: sqlite3.Connection,
    sid: str,
    turn: Turn,
    *,
    result: inference.Billable | None,
    outcome: str,
    seconds: float,
    repair: bool = False,
    trace: AgentTrace | None = None,
) -> None:
    """Use the caller's transaction. Never include provider error text in telemetry."""
    if not turn.assisted:
        return
    now = time.time_ns()
    trace_id = secrets.token_hex(16)
    if outcome not in (*SUCCESS, "invalid", "expired", "timeout"):
        outcome = "unavailable"
    try:
        inserted = db.execute(
            """INSERT INTO assisted_traces
               (trace_id,session,turn_id,started,ended,model,pack,catalogue,instructions,
                outcome,requests,tokens,usd,pending)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(session,turn_id) DO NOTHING""",
            (
                trace_id,
                sid,
                turn.turn_id,
                now - int(seconds * 1e9),
                now,
                inference.MODEL,
                PACK.id,
                catalogue.ID,
                hashlib.sha256(inference.INSTRUCTIONS.encode()).hexdigest()[:12],
                outcome,
                result.requests if result else None,
                result.tokens if result else None,
                str(result.cost) if result and result.cost is not None else None,
                TURN if os.getenv(ENDPOINT) else 0,
            ),
        )
        if inserted.rowcount:
            if repair:
                db.execute("INSERT INTO assisted_repairs VALUES (?)", (trace_id,))
            shared = turn.share and _reviewable(turn.text)
            if shared:
                db.execute("INSERT INTO review_samples VALUES (?,?)", (trace_id, turn.text))
            if trace is not None and (trace.local or (shared and turn.share_langsmith)):
                reply = result.reply if isinstance(result, inference.Result) else None
                monitoring.enqueue(db, sid, trace_id, trace, turn.text, reply)
    except sqlite3.Error, ValueError, OverflowError:
        return  # An expired session or unavailable telemetry cannot invalidate a model turn.


def latest(db: sqlite3.Connection, sid: str) -> str | None:
    try:
        row = db.execute(
            "SELECT turn_id FROM assisted_traces WHERE session=? ORDER BY ended DESC LIMIT 1",
            (sid,),
        ).fetchone()
        return row[0] if row else None
    except sqlite3.Error:
        return None


def flagged(db: sqlite3.Connection, sid: str, turn_id: str | None) -> bool:
    if turn_id is None:
        return False
    try:
        return bool(
            db.execute(
                "SELECT 1 FROM assisted_traces WHERE session=? AND turn_id=? AND reason IS NOT NULL",
                (sid, turn_id),
            ).fetchone()
        )
    except sqlite3.Error:
        return False


def flag(db: sqlite3.Connection, sid: str, data: Feedback) -> bool:
    """Call only inside an owner-checked session. The first report wins."""
    try:
        row = db.execute(
            """UPDATE assisted_traces SET reason=?, flagged=?, pending=pending | ?
               WHERE session=? AND turn_id=? AND reason IS NULL""",
            (data.reason, time.time_ns(), FLAG if os.getenv(ENDPOINT) else 0, sid, data.turn_id),
        )
        return bool(
            row.rowcount
            or db.execute(
                "SELECT 1 FROM assisted_traces WHERE session=? AND turn_id=? AND reason=?",
                (sid, data.turn_id, data.reason),
            ).fetchone()
        )
    except sqlite3.Error:
        return False


def _attribute(key: str, value: str | int | bool) -> dict[str, object]:
    if isinstance(value, bool):
        return {"key": key, "value": {"boolValue": value}}
    kind = "intValue" if isinstance(value, int) else "stringValue"
    return {"key": key, "value": {kind: str(value)}}


def _spans(row: sqlite3.Row) -> list[dict[str, object]]:
    """Whitelist outgoing fields. Use stable span IDs across delivery retries."""
    trace_id: str = row["trace_id"]
    spans: list[dict[str, object]] = []
    if row["pending"] & TURN:
        keys = (
            "model",
            "pack",
            "catalogue",
            "instructions",
            "outcome",
            "requests",
            "tokens",
            "usd",
        )
        attributes = [_attribute(k, row[k]) for k in keys if row[k] is not None]
        attributes.append(_attribute("repair", bool(row["repair"])))
        spans.append(
            dict(
                name="assisted.turn",
                kind=1,
                traceId=trace_id,
                spanId=trace_id[:16],
                startTimeUnixNano=str(row["started"]),
                endTimeUnixNano=str(row["ended"]),
                attributes=attributes,
                status={"code": 1 if row["outcome"] in SUCCESS else 2},
            )
        )
    if row["pending"] & FLAG:
        spans.append(
            dict(
                name="assisted.feedback",
                kind=1,
                traceId=trace_id,
                spanId=trace_id[16:],
                parentSpanId=trace_id[:16],
                startTimeUnixNano=str(row["flagged"]),
                endTimeUnixNano=str(row["flagged"]),
                attributes=[_attribute("reason", row["reason"])],
            )
        )
    return spans


class _PartialSuccess(BaseModel):
    rejectedSpans: int = Field(default=0, ge=0)


class _ExportResponse(BaseModel):
    partialSuccess: _PartialSuccess | None = None


def _send(endpoint: str, spans: list[dict[str, object]]) -> int | None:
    url = urlsplit(endpoint)
    if not url.hostname or url.username is not None or url.fragment or url.query:
        return None
    connection: HTTPConnection
    if url.scheme == "https":
        connection = HTTPSConnection(url.hostname, url.port, timeout=3)
    elif url.scheme == "http" and url.hostname in ("localhost", "127.0.0.1", "::1"):
        connection = HTTPConnection(url.hostname, url.port, timeout=3)
    else:
        return None
    resource = {"attributes": [_attribute("service.name", "aura-goblin")]}
    scope = {"scope": {"name": "aura_goblin.traces"}, "spans": spans}
    body = json.dumps({"resourceSpans": [{"resource": resource, "scopeSpans": [scope]}]})
    headers = {"Content-Type": "application/json"}
    if token := os.getenv("AURAGOBLIN_OTLP_TOKEN"):
        headers["Authorization"] = f"Bearer {token}"
    with closing(connection):
        connection.request("POST", url.path or "/v1/traces", body, headers)
        response = connection.getresponse()
        if response.status != 200:
            return None
        result = _ExportResponse.model_validate_json(response.read(4096))
        # OTLP collectors can partially accept a batch. Never replay accepted spans.
        if result.partialSuccess:
            return max(0, len(spans) - result.partialSuccess.rejectedSpans)
        return len(spans)


def flush(path: Path) -> int:
    """Send one bounded batch outside the request path and outside any DB transaction."""
    endpoint = os.getenv(ENDPOINT)
    if not endpoint or not path.is_file():
        return 0
    try:
        with closing(sqlite3.connect(path, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT trace_id,started,ended,model,pack,catalogue,instructions,outcome,requests,tokens,
                          usd,reason,flagged,pending,assisted_repairs.trace_id IS NOT NULL AS repair
                   FROM assisted_traces LEFT JOIN assisted_repairs USING(trace_id)
                   JOIN sessions ON session=sessions.id
                   WHERE pending>0 AND expires>? ORDER BY ended LIMIT 50""",
                (time.time(),),
            ).fetchall()
            spans = [span for row in rows for span in _spans(row)]
            if not spans or (sent := _send(endpoint, spans)) is None:
                return 0
            with db:
                db.executemany(
                    "UPDATE assisted_traces SET pending=pending & ~? WHERE trace_id=?",
                    [(row["pending"], row["trace_id"]) for row in rows],
                )
            return sent
    except HTTPException, OSError, ValueError, sqlite3.Error:
        return 0


class CapabilityCase(Input):
    source: str
    request: str = Field(min_length=1, max_length=1200)
    expected: Literal["ask", "explain", "propose"]
    criteria: str = Field(min_length=1, max_length=550)

    @field_validator("request", "criteria")
    @classmethod
    def _safe(cls, text: str) -> str:
        if not _reviewable(text):
            raise ValueError("Use a short anonymised description.")
        return text


def stats(db: sqlite3.Connection) -> dict[str, object]:
    """Include reports without shared text. Never read the underlying requests."""
    outcomes: Counter[str] = Counter()
    reports: Counter[str] = Counter()
    shared = queued = 0
    for outcome, reason, count, samples, pending in db.execute(
        """SELECT outcome, reason, COUNT(*), COUNT(review_samples.trace_id),
                  SUM(pending>0 OR COALESCE(run_sent=0 OR (reason IS NOT NULL AND feedback_sent=0),0))
           FROM assisted_traces JOIN sessions ON session=sessions.id
           LEFT JOIN review_samples USING(trace_id)
           LEFT JOIN langsmith_delivery USING(trace_id)
           WHERE expires>? GROUP BY outcome, reason""",
        (time.time(),),
    ):
        outcomes[outcome] += count
        if reason:
            reports[reason] += count
        shared += samples
        queued += pending
    return dict(
        turns=outcomes.total(), outcomes=outcomes, reports=reports, shared=shared, queued=queued
    )


def review(db: sqlite3.Connection) -> list[dict[str, str]]:
    """Blind the reviewer to outcomes. Include both reported problems and controls."""
    rows = db.execute(
        """WITH samples AS (
               SELECT trace_id,request,
                      (reason IS NOT NULL OR outcome NOT IN ('ask','propose','explain')) issue
               FROM review_samples JOIN assisted_traces USING(trace_id)
               JOIN sessions ON session=sessions.id WHERE expires>?
           ), flagged AS (SELECT * FROM samples WHERE issue ORDER BY random() LIMIT 15),
           controls AS (SELECT * FROM samples WHERE NOT issue ORDER BY random() LIMIT 5)
           SELECT trace_id,request FROM (
               SELECT * FROM flagged UNION ALL SELECT * FROM controls
           ) ORDER BY random()""",
        (time.time(),),
    )
    return [dict(trace_id=trace_id, request=request) for trace_id, request in rows]


def _main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--db", type=Path, default=os.getenv("AURAGOBLIN_DB", ".local/sessions.db"))
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("flush")
    sub.add_parser("stats")
    sub.add_parser("review")
    sub.add_parser("label").add_argument("trace_id")
    args = parser.parse_args()
    if args.action == "flush":
        print(
            f"Delivered {flush(args.db)} OTLP spans and {monitoring.flush(args.db)} LangSmith records."
        )
        return
    with closing(sqlite3.connect(args.db.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        if args.action == "stats":
            print(json.dumps(stats(db), indent=2))
            return
        if args.action == "review":
            print(json.dumps(review(db), indent=2))
            return
        row = db.execute(
            """SELECT outcome,reason FROM review_samples JOIN assisted_traces USING(trace_id)
               JOIN sessions ON session=sessions.id WHERE trace_id=? AND expires>?""",
            (args.trace_id, time.time()),
        ).fetchone()
        if not row:
            raise SystemExit("Shared sample unavailable.")
        print(
            "Enter three lines. Give an anonymous standalone request, expected action "
            "(ask/explain/propose), then test criteria.",
            file=sys.stderr,
        )
        try:
            case = CapabilityCase.model_validate(
                dict(
                    source="trace:" + args.trace_id,
                    request=input(),
                    expected=input(),
                    criteria=input(),
                )
            )
        except EOFError, ValidationError:
            raise SystemExit("Check the action and remove sensitive details.") from None
        print(case.model_dump_json(indent=2))
        print(f"Observed {row[0]}. Report {row[1] or 'none'}.", file=sys.stderr)


if __name__ == "__main__":
    _main()
