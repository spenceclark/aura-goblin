"""Synthetic traces only. No configured collector or provider receives these requests."""

import json
import os
import sqlite3
import sys
import time
from contextlib import closing
from decimal import Decimal
from io import StringIO
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from uuid import UUID, uuid4, uuid5

import pytest
from fastapi.testclient import TestClient
from langsmith import Client
from langsmith.utils import LangSmithConflictError
from pydantic import ValidationError
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage

from aura_goblin import catalogue, inference, monitoring, traces
from aura_goblin.api import create_app
from aura_goblin.workspace import Turn

SID = "private-session"
TURN = Turn(assisted=True, turn_id="private-turn", base_revision=0, text="Track Rejuvenation")
FLAG = traces.Feedback(turn_id=TURN.turn_id, reason="misunderstood")
RESULT = inference.Result(inference.Explain(answer="private-answer"), 501, Decimal("0.002"), 2)


@pytest.fixture
def db(tmp_path, monkeypatch):
    monkeypatch.delenv(traces.ENDPOINT, raising=False)
    monkeypatch.delenv("AURAGOBLIN_OTLP_TOKEN", raising=False)
    with closing(sqlite3.connect(tmp_path / "sessions.db")) as conn:
        conn.executescript(
            "PRAGMA foreign_keys=ON; CREATE TABLE sessions(id TEXT PRIMARY KEY,expires REAL);"
            + traces.SCHEMA
        )
        conn.execute("INSERT INTO sessions VALUES (?,?)", (SID, time.time() + 180))
        conn.commit()
        yield conn


def record(db, turn=TURN, share=False, local=False):
    turn = turn.model_copy(update={"share": share})
    traces.record(
        db,
        SID,
        turn,
        trace=traces.capture(turn, local=local),
        result=RESULT,
        outcome="explain",
        seconds=0.25,
    )
    db.commit()


@pytest.fixture
def langsmith(monkeypatch):
    client = Mock(spec=Client)
    client.read_project.return_value = SimpleNamespace(id=uuid4())
    factory = Mock(return_value=client)
    monkeypatch.setattr(monitoring, "_client", factory)
    monkeypatch.setenv("LANGSMITH_ENDPOINT", monitoring.EU + "/")
    monkeypatch.setenv("LANGSMITH_API_KEY", "private-key")
    monkeypatch.setenv(monitoring.PROJECT, "sandbox")
    return factory


@pytest.mark.parametrize("key,disabled", [(True, False), (False, False), (True, True)])
def test_local_launcher_traces_by_default_only_with_key(tmp_path, monkeypatch, key, disabled):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "tools"))
    import serve_monitored

    monkeypatch.setattr(os, "environ", dict(os.environ))
    monkeypatch.setenv("AURAGOBLIN_DB", str(tmp_path / "dev.db"))
    monkeypatch.setenv("AURAGOBLIN_AI", "0")
    if key:
        monkeypatch.setenv("LANGSMITH_API_KEY", "synthetic")
    monkeypatch.setattr(sys, "argv", ["editor", "--no-tracing"] if disabled else ["editor"])
    server = Mock()
    monkeypatch.setattr(serve_monitored.uvicorn, "run", server)
    promotions = Mock()
    monkeypatch.setattr(serve_monitored, "start_promotions", promotions)
    serve_monitored.main()
    assert server.call_args.kwargs["host"] == "127.0.0.1"
    assert server.call_args.kwargs["proxy_headers"] is False
    enabled = key and not disabled
    assert promotions.call_count == int(enabled)
    assert monitoring.destination() == ((monitoring.EU, "AuraGoblin") if enabled else None)
    with TestClient(server.call_args.args[0]) as editor:
        view = editor.post("/sessions", json={"mode": "create"}).json()
        assert view["langsmith_auto"] is view["langsmith"] is enabled


def test_failed_llm_call_keeps_only_exception_type(tmp_path, monkeypatch, langsmith):
    agent = inference.DeepSeek("private-provider-key")
    monkeypatch.setattr(inference, "configured", lambda: agent)
    path = tmp_path / "failure.db"

    def fail(messages, info):
        raise RuntimeError("private-provider-error")

    with (
        agent.agent.override(model=FunctionModel(fail)),
        TestClient(create_app(path, local_development=True)) as editor,
    ):
        sid = editor.post("/sessions", json={"mode": "create"}).json()["id"]
        result = editor.post(f"/sessions/{sid}/turns", json=TURN.model_dump())
        assert result.status_code == 503
    assert monitoring.flush(path) == 1
    root, child = langsmith.return_value.create_run.call_args_list
    assert root.kwargs["error"] == "unavailable"
    assert child.kwargs["error"] == "RuntimeError"
    assert "private-provider" not in str(child)


def test_langsmith_key_alone_never_queues_or_backfills(db, tmp_path, langsmith, monkeypatch):
    monkeypatch.delenv(monitoring.PROJECT)
    assert monitoring.destination() is None
    record(db, TURN.model_copy(update={"share_langsmith": True}), share=True)
    monkeypatch.setenv(monitoring.PROJECT, "sandbox")
    with db:
        assert traces.flag(db, SID, FLAG)
    assert not db.execute("SELECT 1 FROM langsmith_delivery").fetchall()
    assert monitoring.flush(tmp_path / "sessions.db") == 0
    langsmith.assert_not_called()


@pytest.mark.parametrize("local", [False, True])
def test_langsmith_turn_with_tool_call_and_retry(tmp_path, langsmith, monkeypatch, local):
    agent = inference.DeepSeek("private-provider-key")
    monkeypatch.setattr(inference, "configured", lambda: agent)
    monkeypatch.setenv("LANGSMITH_TRACING", "true")
    monkeypatch.setenv("AURAGOBLIN_DAILY_TOKENS", "1000000")
    path = tmp_path / "test.db"
    calls = 0

    def respond(messages, info):
        nonlocal calls
        calls += 1
        if calls == 4:
            part = ToolCallPart("get_capabilities", {"component": "icon", "query": "zoom"})
        else:
            answer = "Earlier private answer" if calls == 1 else "Zoom controls cropping."
            part = ToolCallPart(
                info.output_tools[0].name, {"result": {"kind": "explain", "answer": answer}}
            )
        return ModelResponse(parts=[part], usage=RequestUsage(input_tokens=11, output_tokens=9))

    with (
        agent.agent.override(model=FunctionModel(respond)),
        TestClient(
            create_app(path, local_development=local), base_url="http://localhost"
        ) as editor,
        closing(sqlite3.connect(path)) as db,
    ):
        view = editor.post("/sessions", json={"mode": "create"}).json()
        assert view["langsmith"] and view["langsmith_auto"] is local
        url = "/sessions/" + view["id"] + "/turns"
        first = TURN.model_dump() | {"text": "Earlier private question"}
        assert editor.post(url, json=first).status_code == 200
        for n in range(2):
            assert (
                editor.post(
                    url, json=first | {"turn_id": str(n), "text": f"Intervening turn {n}"}
                ).status_code
                == 200
            )
        assert monitoring.flush(path) == 3 * int(local)
        langsmith.return_value.reset_mock()
        second = TURN.model_dump() | dict(
            turn_id="next", text="How does zoom work?", share=not local, share_langsmith=not local
        )
        response = editor.post(url, json=second)
        assert response.status_code == 200, response.text
        assert bool(traces.review(db)) is not local
        assert traces.stats(db)["queued"] == 1
        client = langsmith.return_value
        client.create_run.side_effect = [None, TimeoutError("private-provider-error")]
        assert monitoring.flush(path) == 0
        assert db.execute("SELECT COUNT(*) FROM langsmith_payloads").fetchone() == (1,)
        client.create_run.side_effect = [LangSmithConflictError("sent"), None, None, None]
        assert monitoring.flush(path) == 1
        assert not db.execute("SELECT 1 FROM langsmith_payloads").fetchall()
        initial, failed, root, first_llm, tool, last_llm = client.create_run.call_args_list
        assert initial == root and failed == first_llm
        assert root.kwargs["outputs"]["reply"]["answer"] == "Zoom controls cropping."
        assert root.kwargs["tags"] == ["explain", "local-development" if local else "shared"]
        thread = root.kwargs["extra"]["metadata"]["thread_id"]
        assert UUID(thread).version == 7 and thread != view["id"]
        for child in (first_llm, tool, last_llm):
            assert child.kwargs["extra"]["metadata"]["thread_id"] == thread
            assert child.kwargs["parent_run_id"] == child.kwargs["trace_id"] == root.kwargs["id"]
            assert child.kwargs["dotted_order"].startswith(root.kwargs["dotted_order"] + ".")
        assert first_llm.kwargs["run_type"] == last_llm.kwargs["run_type"] == "llm"
        assert first_llm.kwargs["outputs"]["usage_metadata"]["total_tokens"] == 20
        inputs = first_llm.kwargs["inputs"]
        captured = json.loads(inputs["messages"][1]["content"])
        assert ("memory" in captured) is local and ("previous" in captured) is local
        assert inputs["messages"][0] == {"role": "system", "content": inference.INSTRUCTIONS}
        assert inputs["tools"] and "How does zoom work?" in str(inputs)
        assert tool.args == ("get_capabilities",) and tool.kwargs["run_type"] == "tool"
        assert tool.kwargs["inputs"]["query"] == "zoom"
        assert tool.kwargs["outputs"]["result"]["matches"]
        assert last_llm.kwargs["inputs"]["messages"][-1]["role"] == "tool"
        sent = str(client.create_run.call_args_list)
        assert ("Earlier private" in sent) is local
        assert all(
            value not in sent for value in (view["id"], "private-provider-key", TURN.turn_id)
        )
        assert editor.post(url, json=TURN.model_dump() | {"turn_id": "third"}).status_code == 200
        assert traces.stats(db)["queued"] == int(local)


def test_old_metadata_only_turn_is_not_sent_after_upgrade(db, tmp_path, langsmith):
    record(db)
    db.execute(
        "INSERT INTO langsmith_delivery(trace_id, endpoint, project, share) "
        "SELECT trace_id, ?, 'sandbox', 0 FROM assisted_traces",
        (monitoring.EU,),
    )
    db.executescript(traces.SCHEMA)
    with db:
        assert traces.flag(db, SID, FLAG)
    assert monitoring.flush(tmp_path / "sessions.db") == 0
    assert traces.stats(db)["queued"] == 0
    langsmith.assert_not_called()


def test_thread_survives_delivery_and_private_gaps_without_linking_workspaces(
    db, tmp_path, langsmith
):
    path = tmp_path / "sessions.db"
    shared = TURN.model_copy(update={"share": True, "share_langsmith": True})
    record(db, shared, share=True)
    assert monitoring.flush(path) == 1
    record(db, TURN.model_copy(update={"turn_id": "private-gap", "text": "private-gap"}))
    assert monitoring.flush(path) == 0
    db.executescript(traces.SCHEMA)
    record(db, shared.model_copy(update={"turn_id": "second"}), share=True)
    with db:
        db.execute("INSERT INTO sessions VALUES (?,?)", ("other-session", time.time() + 180))
        traces.record(
            db,
            "other-session",
            shared,
            result=RESULT,
            seconds=1,
            outcome="explain",
            trace=traces.capture(shared, local=False),
        )
    record(db, TURN.model_copy(update={"turn_id": "local"}), local=True)
    assert monitoring.flush(path) == 3
    sent = langsmith.return_value.create_run.call_args_list
    first, second, other, local = [call.kwargs["extra"]["metadata"]["thread_id"] for call in sent]
    assert first == second and len({first, other, local}) == 3
    assert all(text not in str(sent) for text in (SID, "private-gap", "other-session"))
    with db:
        db.execute("DELETE FROM sessions")
    assert not db.execute("SELECT * FROM langsmith_threads").fetchall()


@pytest.mark.parametrize(
    "share,external,text,local,cloud",
    [
        (False, False, TURN.text, False, False),
        (False, True, TURN.text, False, False),
        (True, False, TURN.text, True, False),
        (True, True, TURN.text, True, True),
        (True, True, "sk-or-private-key", False, False),
        (True, True, "private-name@example.test", False, False),
        (True, True, "!FA:2!private-export", False, False),
    ],
)
def test_langsmith_text_needs_both_consents_and_reviewable_input(
    db, tmp_path, langsmith, share, external, text, local, cloud
):
    turn = TURN.model_copy(update={"share_langsmith": external, "text": text})
    record(db, turn, share=share)
    assert bool(traces.review(db)) == local
    langsmith.assert_not_called()
    if not cloud:
        with db:
            assert traces.flag(db, SID, FLAG)
        assert traces.stats(db)["queued"] == 0
        assert not db.execute("SELECT 1 FROM langsmith_payloads").fetchall()
        assert monitoring.flush(tmp_path / "sessions.db") == 0
        langsmith.assert_not_called()
        return
    assert traces.stats(db)["queued"] == 1
    assert monitoring.flush(tmp_path / "sessions.db") == 1
    langsmith.assert_called_once_with(monitoring.EU)
    client = langsmith.return_value
    call = client.create_run.call_args
    assert call.args == ("assisted.turn",)
    assert call.kwargs["inputs"] == {"request": text}
    assert call.kwargs["outputs"] == {"outcome": "explain", "reply": RESULT.reply.model_dump()}
    assert call.kwargs["project_name"] == "sandbox"
    assert call.kwargs["tags"] == ["explain", "shared"]
    assert set(call.kwargs["extra"]["metadata"]) == {
        "thread_id",
        "model",
        "pack",
        "catalogue",
        "instructions",
        "repair",
        "requests",
        "tokens",
        "usd",
    }
    assert all(value not in str(call) for value in (SID, TURN.turn_id, "private-key"))
    client.create_feedback.assert_not_called()
    assert traces.stats(db)["queued"] == 0


def test_repair_attempt_survives_upgrade_timeout_and_duplicate_delivery(
    db, tmp_path, langsmith, monkeypatch
):
    path = tmp_path / "sessions.db"
    monkeypatch.setenv(traces.ENDPOINT, "http://localhost:4318/v1/traces")
    spans = []

    def collect(endpoint, batch):
        spans.extend(batch)
        return len(batch)

    monkeypatch.setattr(traces, "_send", collect)
    # Start with a queued turn from a pre-repair database. Reopening must
    # preserve the original trace and both delivery queues.
    db.execute("DROP TABLE assisted_repairs")
    record(db, local=True)
    db.executescript(traces.SCHEMA)
    for turn_id, result, outcome in (
        (TURN.turn_id, RESULT, "explain"),  # A retry cannot relabel an earlier turn.
        ("repaired", RESULT, "propose"),
        ("rejected", inference.Rejected(600, Decimal("0.001"), 2), "invalid"),
        ("timed-out", None, "timeout"),
    ):
        with db:
            traces.record(
                db,
                SID,
                TURN.model_copy(update={"turn_id": turn_id}),
                result=result,
                outcome=outcome,
                seconds=0.5,
                repair=True,
                trace=traces.capture(TURN, local=True),
            )
    db.executescript(traces.SCHEMA)
    expected = {"explain": False, "propose": True, "invalid": True, "timeout": True}
    assert traces.stats(db)["queued"] == len(expected)
    assert monitoring.flush(path) == len(expected)
    for call in langsmith.return_value.create_run.call_args_list:
        outcome = call.kwargs["outputs"]["outcome"]
        assert call.kwargs["extra"]["metadata"]["repair"] is expected[outcome]
        assert call.kwargs["inputs"] == {"request": TURN.text}
        if outcome == "invalid":
            assert call.kwargs["extra"]["metadata"]["tokens"] == 600
    assert traces.flush(path) == len(expected)
    for span in spans:
        values = {entry["key"]: entry["value"] for entry in span["attributes"]}
        outcome = values["outcome"]["stringValue"]
        assert values["repair"]["boolValue"] is expected[outcome]
    assert traces.stats(db)["queued"] == 0
    assert TURN.text not in str(spans) and "private-" not in str(spans)
    assert not traces.review(db)
    assert db.execute("SELECT COUNT(*) FROM assisted_repairs").fetchone() == (3,)
    db.execute("DELETE FROM sessions")
    assert not db.execute("SELECT 1 FROM assisted_repairs").fetchall()


def test_langsmith_retries_turn_and_late_report_independently(
    db, tmp_path, langsmith, capsys, caplog
):
    path = tmp_path / "sessions.db"
    client = langsmith.return_value
    client.create_run.side_effect = [OSError("private-provider-error"), None]
    record(db, local=True)
    trace_id = db.execute("SELECT trace_id FROM assisted_traces").fetchone()[0]
    run_id = UUID(hex=trace_id)
    assert monitoring.flush(path) == 0
    assert traces.stats(db)["queued"] == 1
    assert monitoring.flush(path) == 1
    assert traces.stats(db)["queued"] == 0
    first, retry = client.create_run.call_args_list
    assert first == retry and first.kwargs["id"] == run_id
    assert first.kwargs["inputs"] == {"request": TURN.text}
    assert first.kwargs["tags"] == ["explain", "local-development"]
    assert (first.kwargs["end_time"] - first.kwargs["start_time"]).total_seconds() == pytest.approx(
        0.25, abs=0.000002
    )
    with db:
        assert traces.flag(db, SID, FLAG)
    assert traces.stats(db)["queued"] == 1
    client.create_feedback.side_effect = [
        TimeoutError("private-response"),
        LangSmithConflictError("already received"),
    ]
    assert monitoring.flush(path) == 0
    assert traces.stats(db)["queued"] == 1
    assert monitoring.flush(path) == 1
    assert monitoring.flush(path) == 0
    assert traces.stats(db)["queued"] == 0
    assert client.create_run.call_count == 2
    client.read_project.assert_called_with(project_name="sandbox")
    report, repeat = client.create_feedback.call_args_list
    assert report == repeat and report.args == (run_id, "player_report")
    assert report.kwargs["value"] == FLAG.reason and report.kwargs["score"] == 1
    assert report.kwargs["feedback_id"] == uuid5(run_id, "player_report")
    assert report.kwargs["session_id"] == client.read_project.return_value.id
    assert report.kwargs["start_time"] == first.kwargs["start_time"]
    assert report.kwargs["extend_trace_retention"] is False
    captured = str(capsys.readouterr()) + caplog.text
    assert "private-" not in captured and TURN.text not in captured


def test_delivery_to_one_destination_preserves_the_other_queue(
    db, tmp_path, langsmith, monkeypatch
):
    path = tmp_path / "sessions.db"
    monkeypatch.setenv(traces.ENDPOINT, "http://localhost:4318/v1/traces")
    batches = []

    def send(endpoint, spans):
        batches.append(spans)
        return len(spans)

    monkeypatch.setattr(traces, "_send", send)
    record(db, TURN.model_copy(update={"share_langsmith": True}), share=True)
    with db:
        assert traces.flag(db, SID, FLAG)
    assert traces.stats(db)["queued"] == 1
    assert monitoring.flush(path) == 2
    assert traces.stats(db)["queued"] == 1
    assert traces.flush(path) == 2
    assert traces.stats(db)["queued"] == 0
    assert TURN.text not in str(batches)
    assert langsmith.return_value.create_run.call_args.kwargs["inputs"] == {"request": TURN.text}


def test_langsmith_queued_samples_never_change_destination_and_follow_deletion(
    db, tmp_path, langsmith, monkeypatch
):
    path = tmp_path / "sessions.db"
    record(db, TURN.model_copy(update={"share_langsmith": True}), share=True)
    with db:
        assert traces.flag(db, SID, FLAG)
    for setting, value in (
        ("LANGSMITH_ENDPOINT", monitoring.US),
        ("LANGSMITH_ENDPOINT", "https://invalid.example"),
        (monitoring.PROJECT, "other-project"),
        ("LANGSMITH_API_KEY", ""),
    ):
        with monkeypatch.context() as config:
            config.setenv(setting, value)
            assert monitoring.flush(path) == 0
    with db:
        db.execute("UPDATE sessions SET expires=0")
    assert monitoring.flush(path) == 0
    assert traces.stats(db)["queued"] == 0
    with db:
        db.execute("DELETE FROM sessions")
    assert not db.execute("SELECT * FROM langsmith_delivery").fetchall()
    assert monitoring.flush(path) == 0
    langsmith.assert_not_called()


def test_langsmith_deletion_during_delivery_stops_queued_samples(db, tmp_path, langsmith):
    for i in range(2):
        record(db, TURN.model_copy(update={"turn_id": str(i), "share_langsmith": True}), share=True)

    def delete_draft(*args, **kwargs):
        with db:
            db.execute("DELETE FROM sessions")

    langsmith.return_value.create_run.side_effect = delete_draft
    assert monitoring.flush(tmp_path / "sessions.db") == 1
    langsmith.return_value.create_run.assert_called_once()


def test_no_implicit_sharing_or_retroactive_consent(db):
    assert traces.latest(db, SID) is None
    record(db, TURN.model_copy(update={"assisted": False}), share=True)
    assert traces.latest(db, SID) is None
    record(db)
    record(db, share=True)
    assert traces.latest(db, SID) == TURN.turn_id
    assert traces.flag(db, SID, FLAG)
    assert not traces.review(db)
    row = db.execute("SELECT * FROM assisted_traces").fetchall()
    assert len(row) == 1
    assert TURN.text not in str(row) and "private-answer" not in str(row)
    assert db.execute("SELECT requests,pending FROM assisted_traces").fetchone() == (2, 0)


@pytest.mark.parametrize(
    "text",
    [
        "!WA:2!x",
        "!FA:2!y",
        "function() end",
        "me@example.test",
        "sk-or-secret",
        "Bearer abc",
        "https://example.test",
        "password abc",
        "x" * 90,
        "hello\nworld",
    ],
)
def test_exclude_suspicious_text_even_with_consent(db, text):
    record(db, TURN.model_copy(update={"text": text}), share=True)
    assert traces.latest(db, SID) == TURN.turn_id
    assert not traces.review(db)


def test_stats_include_private_reports_without_identifiers_or_text(db, monkeypatch):
    record(db)
    assert traces.flag(db, SID, FLAG)
    monkeypatch.setenv(traces.ENDPOINT, "http://localhost:4318/v1/traces")
    record(db, TURN.model_copy(update={"turn_id": "another"}), share=True)
    assert traces.stats(db) == {
        "turns": 2,
        "outcomes": {"explain": 2},
        "reports": {"misunderstood": 1},
        "shared": 1,
        "queued": 1,
    }
    db.execute("UPDATE sessions SET expires=0")
    assert traces.stats(db)["turns"] == 0


def test_feedback_is_scoped_bounded_and_idempotent(db):
    record(db, share=True)
    with pytest.raises(ValidationError):
        traces.Feedback(turn_id=TURN.turn_id, reason="private-note")
    with pytest.raises(ValidationError):
        traces.Feedback(turn_id=TURN.turn_id, reason="other", text="private-note")
    assert not traces.flagged(db, SID, TURN.turn_id)
    assert not traces.flag(db, "other-session", FLAG)
    assert not traces.flag(db, SID, FLAG.model_copy(update={"turn_id": "another"}))
    assert traces.flag(db, SID, FLAG) and traces.flag(db, SID, FLAG)
    assert not traces.flag(db, SID, FLAG.model_copy(update={"reason": "other"}))
    assert traces.flagged(db, SID, traces.latest(db, SID))
    assert not traces.flagged(db, "other-session", TURN.turn_id)
    assert traces.review(db)
    db.execute("UPDATE sessions SET expires=0")
    assert not traces.review(db)
    db.execute("DELETE FROM sessions")
    assert not db.execute("SELECT * FROM review_samples").fetchall()
    assert not db.execute("SELECT * FROM assisted_traces").fetchall()


def test_export_flush_retries_then_sends_only_metadata(db, tmp_path, monkeypatch):
    path = tmp_path / "sessions.db"
    calls = []

    class Collector:
        def __init__(self, host, port, timeout):
            assert (host, port, timeout) == ("collector.example", 8443, 3)

        def request(self, method, route, body, headers):
            assert method == "POST" and route == "/v1/traces"
            assert headers["Authorization"] == "Bearer private-token"
            assert headers["Content-Type"] == "application/json"
            assert all(part not in body for part in ("private-", TURN.text, inference.INSTRUCTIONS))
            calls.append(json.loads(body)["resourceSpans"][0]["scopeSpans"][0]["spans"])
            if len(calls) == 1:
                raise OSError("collector offline")
            # No DB lock over the network. A new flag arriving mid-flight must survive.
            if len(calls) == 2:
                with db:
                    assert traces.flag(db, SID, FLAG)

        def getresponse(self):
            return self

        status = 200

        def read(self, size):
            return b"{}"

        def close(self):
            pass

    monkeypatch.setattr(traces, "HTTPSConnection", Collector)
    monkeypatch.setenv(traces.ENDPOINT, "https://collector.example:8443/v1/traces")
    monkeypatch.setenv("AURAGOBLIN_OTLP_TOKEN", "private-token")
    record(db, share=True)
    assert not calls
    assert traces.flush(path) == 0
    assert traces.flush(path) == 1
    assert traces.flush(path) == 1
    assert traces.flush(path) == 0
    assert calls[0] == calls[1]
    (turn,), _, (flag,) = calls
    assert turn["traceId"] == flag["traceId"] == traces.review(db)[0]["trace_id"]
    assert flag["parentSpanId"] == turn["spanId"]
    assert flag["attributes"][0]["value"] == {"stringValue": FLAG.reason}
    attrs = {item["key"]: item["value"] for item in turn["attributes"]}
    assert attrs["catalogue"] == {"stringValue": catalogue.ID}
    assert attrs["requests"] == {"intValue": "2"} and attrs["tokens"] == {"intValue": "501"}
    assert int(turn["endTimeUnixNano"]) - int(turn["startTimeUnixNano"]) == 250000000


def test_errors_and_expired_sessions_do_not_leak(db, tmp_path, monkeypatch):
    path = tmp_path / "sessions.db"
    monkeypatch.setenv(traces.ENDPOINT, "http://no-network.example")
    traces.record(
        db,
        SID,
        TURN.model_copy(update={"share": True}),
        result=None,
        outcome="private-error",
        seconds=0.5,
    )
    db.commit()
    assert db.execute("SELECT outcome FROM assisted_traces").fetchone() == ("unavailable",)
    assert traces.flush(path) == 0
    assert traces.review(db)
    with db:
        db.execute("UPDATE sessions SET expires=0")
    monkeypatch.setattr(traces, "_send", lambda *_: pytest.fail("Sent expired sample"))
    assert traces.flush(path) == 0
    db.execute("DROP TABLE assisted_traces")
    record(db)
    assert traces.latest(db, SID) is None and not traces.flag(db, SID, FLAG)
    assert traces.flush(path) == 0


def test_blind_review_label_and_sanitisation(db, tmp_path, monkeypatch, capsys):
    record(db, share=True)
    with db:
        assert traces.flag(db, SID, FLAG)
    argv = ["traces", "--db", str(tmp_path / "sessions.db")]
    monkeypatch.setattr(sys, "argv", [*argv, "review"])
    traces._main()
    (sample,) = json.loads(capsys.readouterr().out)
    assert set(sample) == {"trace_id", "request"} and sample["request"] == TURN.text
    monkeypatch.setattr(sys, "argv", [*argv, "label", sample["trace_id"]])
    monkeypatch.setattr(
        sys, "stdin", StringIO("Show my Rejuvenation\npropose\nTrack player buff\n")
    )
    traces._main()
    output = capsys.readouterr()
    assert "explain" in output.err and FLAG.reason in output.err
    assert json.loads(output.out) == {
        "source": "trace:" + sample["trace_id"],
        "request": "Show my Rejuvenation",
        "expected": "propose",
        "criteria": "Track player buff",
    }
    monkeypatch.setattr(sys, "stdin", StringIO("a@b.test\nask\nWhich spell?\n"))
    with pytest.raises(SystemExit):
        traces._main()
    assert not capsys.readouterr().out


def test_report_owner_only_keeps_draft_and_expires_with_session(tmp_path, monkeypatch):
    class Agent:
        async def respond(self, prompt):
            return RESULT

    monkeypatch.setattr(inference, "configured", Agent)
    monkeypatch.delenv(traces.ENDPOINT, raising=False)
    path = tmp_path / "test.db"
    app = create_app(path)
    with TestClient(app) as client, closing(sqlite3.connect(path)) as connection:
        created = client.post("/sessions", json=dict(mode="create", recipe="druid")).json()
        url = "/sessions/" + created["id"]
        first = client.post(url + "/turns", json=TURN.model_dump()).json()
        assert not first["flagged"] and first["feedback_turn"] == TURN.turn_id
        assert not traces.review(connection)
        shared = TURN.model_dump() | {"share": True, "turn_id": "second"}
        second = client.post(url + "/turns", json=shared).json()
        assert second["feedback_turn"] == "second"
        assert len(traces.review(connection)) == 1
        report = dict(turn_id="second", reason="other")
        with TestClient(app) as outsider:
            assert outsider.post(url + "/feedback", json=report).status_code == 404
        assert not traces.flagged(connection, created["id"], "second")
        response = client.post(url + "/feedback", json=report)
        assert response.status_code == 200
        assert response.json() == second | {"flagged": True}
        assert client.post(url + "/feedback", json=report).json() == response.json()
        report["reason"] = "wrong_result"
        assert client.post(url + "/feedback", json=report).status_code == 409
        assert connection.execute("SELECT count(*) FROM charges").fetchone() == (2,)
        assert client.delete(url).status_code == 204
        assert not traces.review(connection)
        assert traces.latest(connection, created["id"]) is None


@pytest.mark.parametrize("outcome,code", [("unavailable", 503), ("invalid", 409)])
def test_failed_turn_is_reportable_without_retaining_error_body(
    tmp_path, monkeypatch, outcome, code
):
    class Agent:
        async def respond(self, prompt):
            if outcome == "unavailable":
                raise RuntimeError("private-provider-details")
            reply = inference.Propose.model_validate(
                {"base_revision": 1, "design": {"type": "copy"}}
            )
            return inference.Result(reply, 15, Decimal("0.0001"))

    monkeypatch.setattr(inference, "configured", Agent)
    monkeypatch.delenv(traces.ENDPOINT, raising=False)
    path = tmp_path / "test.db"
    with TestClient(create_app(path)) as client, closing(sqlite3.connect(path)) as db:
        view = client.post("/sessions", json={"mode": "create", "recipe": "druid"}).json()
        url = "/sessions/" + view["id"]
        response = client.post(url + "/turns", json=TURN.model_dump() | {"share": True})
        assert response.status_code == code
        assert db.execute("SELECT outcome FROM assisted_traces").fetchone() == (outcome,)
        assert "private-provider-details" not in str(
            db.execute("SELECT * FROM assisted_traces").fetchall()
        )
        assert traces.review(db)[0]["request"] == TURN.text
        after = client.get(url).json()
        assert after["messages"] == view["messages"]
        assert after["feedback_turn"] == TURN.turn_id
        assert client.post(url + "/feedback", json=FLAG.model_dump()).json()["flagged"]
