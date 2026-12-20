"""Deliver approved LangSmith run trees and reports outside the request path."""

import json
import logging
import os
import sqlite3
import time
from contextlib import closing, suppress
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING, Any
from uuid import UUID, uuid5, uuid7

from pydantic_core import to_json

if TYPE_CHECKING:
    from langsmith import Client

    from .agent_tracing import AgentTrace

PROJECT = "AURAGOBLIN_LANGSMITH_PROJECT"
log = logging.getLogger(__name__)
EU = "https://eu.api.smith.langchain.com"
US = "https://api.smith.langchain.com"
SCHEMA = """
CREATE TABLE IF NOT EXISTS langsmith_threads (
    session TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
    endpoint TEXT NOT NULL, project TEXT NOT NULL, local INTEGER NOT NULL,
    thread_id TEXT NOT NULL UNIQUE,
    PRIMARY KEY (session,endpoint,project,local)
);
CREATE TABLE IF NOT EXISTS langsmith_delivery (
    trace_id TEXT PRIMARY KEY REFERENCES assisted_traces(trace_id) ON DELETE CASCADE,
    endpoint TEXT NOT NULL, project TEXT NOT NULL, share INTEGER NOT NULL,
    run_sent INTEGER NOT NULL DEFAULT 0, feedback_sent INTEGER NOT NULL DEFAULT 0
);
-- Retire legacy metadata-only delivery, including any future reports on those turns.
DELETE FROM langsmith_delivery WHERE share=0;
CREATE TABLE IF NOT EXISTS langsmith_payloads (
    trace_id TEXT PRIMARY KEY REFERENCES langsmith_delivery(trace_id) ON DELETE CASCADE,
    payload BLOB NOT NULL
);
"""


def destination() -> tuple[str, str] | None:
    project = os.getenv(PROJECT, "").strip()
    url = os.getenv("LANGSMITH_ENDPOINT", US).rstrip("/")
    if project and os.getenv("LANGSMITH_API_KEY") and url in (EU, US):
        return url, project
    return None


def enqueue(
    db: sqlite3.Connection,
    sid: str,
    trace_id: str,
    trace: AgentTrace,
    request: str,
    reply: object | None,
) -> None:
    if not (target := destination()):
        return
    db.execute("SAVEPOINT enqueue_run")
    try:
        # Allocate only on an eligible turn. Never expose the session ID or browser cookie.
        scope = (sid, *target, trace.local)
        db.execute(
            "INSERT OR IGNORE INTO langsmith_threads VALUES (?,?,?,?,?)", (*scope, str(uuid7()))
        )
        (thread_id,) = db.execute(
            "SELECT thread_id FROM langsmith_threads WHERE session=? AND endpoint=? AND project=? AND local=?",
            scope,
        ).fetchone()
        payload = to_json(
            dict(
                request=request,
                reply=reply,
                local=trace.local,
                spans=trace.spans,
                thread_id=thread_id,
            )
        )
        db.execute(
            "INSERT INTO langsmith_delivery(trace_id, endpoint, project, share) VALUES (?,?,?,1)",
            (trace_id, *target),
        )
        db.execute("INSERT INTO langsmith_payloads VALUES (?,?)", (trace_id, payload))
    except Exception as exc:
        db.execute("ROLLBACK TO enqueue_run")
        log.warning("LangSmith trace skipped (%s)", type(exc).__name__)
    finally:
        db.execute("RELEASE enqueue_run")


def _order(start: datetime, run_id: UUID) -> str:
    return start.strftime("%Y%m%dT%H%M%S%fZ") + str(run_id)


def _send_tree(client: Client, project: str, run_id: UUID, row: sqlite3.Row) -> None:
    from langsmith.utils import LangSmithConflictError

    # Pre-upgrade, explicitly shared samples have no model payload.
    data = json.loads(row["payload"]) if row["payload"] else {"request": row["sample"]}
    metadata: dict[str, Any] = {
        k: row[k]
        for k in ("model", "pack", "catalogue", "instructions", "requests", "tokens", "usd")
        if row[k] is not None
    }
    metadata["repair"] = bool(row["repair"])
    thread = {"thread_id": data["thread_id"]} if data.get("thread_id") else {}
    metadata.update(thread)
    outcome = row["outcome"]
    outputs = {"outcome": outcome}
    if data.get("reply") is not None:
        outputs["reply"] = data["reply"]
    start = datetime.fromtimestamp(row["started"] / 1e9, UTC)
    order = _order(start, run_id)
    # Stable IDs allow retries after a partial upload without duplicating earlier runs.
    with suppress(LangSmithConflictError):
        client.create_run(
            "assisted.turn",
            inputs={"request": data["request"]},
            run_type="chain",
            project_name=project,
            id=run_id,
            trace_id=run_id,
            dotted_order=order,
            start_time=start,
            end_time=datetime.fromtimestamp(row["ended"] / 1e9, UTC),
            outputs=outputs,
            error=None if outcome in ("ask", "propose", "explain") else outcome,
            tags=[outcome, "local-development" if data.get("local") else "shared"],
            extra={"metadata": metadata},
        )
    for index, span in enumerate(data.get("spans", [])):
        child = uuid5(run_id, str(index))
        started = datetime.fromtimestamp(span["started"] / 1e9, UTC)
        details = {}
        if span["kind"] == "llm":
            details = {
                "ls_provider": "openrouter",
                "ls_model_name": span["name"],
                "ls_model_type": "chat",
            }
        with suppress(LangSmithConflictError):
            client.create_run(
                span["name"],
                inputs=span["inputs"],
                run_type=span["kind"],
                project_name=project,
                id=child,
                trace_id=run_id,
                parent_run_id=run_id,
                dotted_order=order + "." + _order(started, child),
                start_time=started,
                end_time=datetime.fromtimestamp(span["ended"] / 1e9, UTC),
                outputs=span["outputs"],
                error=span["error"],
                extra={"metadata": details | thread},
            )


def _client(endpoint: str):
    from langsmith import Client

    return Client(
        api_url=endpoint,
        api_key=os.environ["LANGSMITH_API_KEY"],
        timeout_ms=4000,
        auto_batch_tracing=False,
        omit_traced_runtime_info=True,
        tracing_sampling_rate=1.0,
    )


def flush(path: Path) -> int:
    """Retry only unsent runs or feedback, independently of the OTLP queue."""
    delivered = 0
    target = destination()
    if not target or not path.is_file():
        return 0
    endpoint, project = target
    try:
        from langsmith.utils import LangSmithConflictError

        with closing(sqlite3.connect(path, timeout=1)) as db:
            db.row_factory = sqlite3.Row
            rows = db.execute(
                """SELECT trace_id
                   FROM langsmith_delivery JOIN assisted_traces USING(trace_id)
                   JOIN sessions ON sessions.id=session
                   WHERE endpoint=? AND project=? AND expires>?
                     AND (NOT run_sent OR (reason IS NOT NULL AND NOT feedback_sent))
                   ORDER BY ended LIMIT 20""",
                (*target, time.time()),
            ).fetchall()
            if not rows:
                return 0
            with closing(_client(endpoint)) as client:
                project_id = None
                for (key,) in rows:
                    # Drafts can expire or be deleted while earlier HTTP requests are in flight.
                    row = db.execute(
                        """SELECT run_sent, feedback_sent, started, ended, outcome,
                                  model, pack, catalogue, instructions, requests, tokens, usd, reason,
                                  assisted_repairs.trace_id IS NOT NULL AS repair,
                                  request AS sample, payload
                           FROM langsmith_delivery JOIN assisted_traces USING(trace_id)
                           JOIN sessions ON sessions.id=session LEFT JOIN review_samples USING(trace_id)
                           LEFT JOIN langsmith_payloads USING(trace_id)
                           LEFT JOIN assisted_repairs USING(trace_id)
                           WHERE trace_id=? AND expires>?""",
                        (key, time.time()),
                    ).fetchone()
                    if row is None:
                        continue
                    run_id = UUID(hex=key)
                    if not row["run_sent"]:
                        _send_tree(client, project, run_id, row)
                        with db:
                            db.execute("DELETE FROM langsmith_payloads WHERE trace_id=?", (key,))
                            db.execute(
                                "UPDATE langsmith_delivery SET run_sent=1 WHERE trace_id=?", (key,)
                            )
                        delivered += 1
                    if row["reason"] and not row["feedback_sent"]:
                        if project_id is None:
                            project_id = client.read_project(project_name=project).id
                        try:
                            client.create_feedback(  # pyright: ignore[reportUnknownMemberType]
                                run_id,
                                "player_report",
                                score=1,
                                value=row["reason"],
                                feedback_id=uuid5(run_id, "player_report"),
                                session_id=project_id,
                                start_time=datetime.fromtimestamp(row["started"] / 1e9, UTC),
                                stop_after_attempt=1,
                                extend_trace_retention=False,
                            )
                        except LangSmithConflictError:
                            pass  # A prior attempt already delivered this exact feedback ID.
                        except Exception as exc:
                            # A newly written run can take time to become visible.
                            log.warning("LangSmith feedback deferred (%s)", type(exc).__name__)
                            continue
                        with db:
                            db.execute(
                                "UPDATE langsmith_delivery SET feedback_sent=1 WHERE trace_id=?",
                                (key,),
                            )
                        delivered += 1
    except Exception as exc:
        # Errors can include request bodies. Leave unacknowledged work queued.
        log.warning("LangSmith delivery deferred (%s)", type(exc).__name__)
    return delivered
