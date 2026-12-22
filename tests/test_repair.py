"""One user turn, at most two billed calls, one review and no automatic approval."""

import asyncio
import json
import sqlite3
from contextlib import closing
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.messages import ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage

from aura_goblin import api
from aura_goblin import inference as ai

TURN = dict(text="Make it 64 px square", assisted=True, turn_id="repair", base_revision=0)


@pytest.mark.parametrize(
    "setting,reason",
    [
        (dict(visibility="always"), "cannot switch"),
        (dict(countdown=dict(size=14)), "time label"),
        (dict(glow_below=4), "expiry glow"),
    ],
)
def test_unsupported_bar_option_reports_the_reason_and_records_a_question(
    scenario, setting, reason
):
    scenario.replies = [
        dict(
            kind="propose",
            base_revision=0,
            unmet_request=None,
            design=dict(
                type="create",
                icons=[
                    dict(
                        type="aura",
                        aura_type="buff",
                        display_name="Buff",
                        spell="druid/Rejuvenation",
                        unit="player",
                        display=dict(type="bar"),
                        **setting,
                    )
                ],
            ),
        )
    ]
    view = scenario.client.post(
        scenario.url + "/turns", json=TURN | {"text": "Create a Rejuvenation bar"}
    ).json()
    assert not view["pending"] and reason in view["messages"][-1]["text"]
    assert scenario.export() == scenario.original
    assert scenario.query("SELECT outcome,requests FROM assisted_traces") == [("ask", 1)]


def edit(**changes):
    return dict(
        kind="propose",
        unmet_request=None,
        base_revision=0,
        design=dict(type="edit", target="root", **changes),
    )


GOOD = edit(size=dict(width=64, height=64))
BAD = edit(visibility="missing", glow_below=3)
MALFORMED = edit(size=dict(width="private-marker", height=64))


class Scenario:
    def __init__(self, path):
        self.path = path
        self.calls = []
        self.replies = [BAD, GOOD]

    def query(self, sql):
        with closing(sqlite3.connect(self.path)) as db:
            return db.execute(sql).fetchall()

    async def model(self, messages, info):
        request = next(
            p.content for m in messages for p in m.parts if isinstance(p, UserPromptPart)
        )
        self.calls.append((json.loads(request), bool(info.function_tools)))
        reply = self.replies[len(self.calls) - 1]
        if reply == "timeout":
            await asyncio.Event().wait()
        if reply == "lookup":
            part = ToolCallPart(info.function_tools[0].name, dict(component="icon", query="zoom"))
        else:
            if callable(reply):
                reply = reply()
            part = ToolCallPart(info.output_tools[0].name, {"result": reply})
        return ModelResponse(
            parts=[part],
            usage=RequestUsage(input_tokens=110, output_tokens=40, cost=Decimal("0.0001")),
            provider_details={"cost": 0.0001},
        )

    def post(self):
        return self.client.post(self.url + "/turns", json=TURN)

    def export(self):
        return self.client.post(self.url + "/export", json={"base_revision": 0}).json()["paste"]

    def unchanged(self):
        view = self.client.get(self.url).json()
        assert view["messages"] == self.start["messages"]
        assert not view["pending"] and self.export() == self.original
        assert self.query("SELECT count(*) FROM flights") == [(0,)]
        assert self.post().json() == view


@pytest.fixture
def scenario(tmp_path, monkeypatch, request):
    agent = ai.DeepSeek("offline")
    monkeypatch.setattr(ai, "configured", lambda: agent)
    monkeypatch.setenv("AURAGOBLIN_DAILY_TOKENS", str(getattr(request, "param", 30000)))
    monkeypatch.setenv("AURAGOBLIN_DAILY_USD", "2")
    s = Scenario(tmp_path / "test.db")
    with (
        agent.agent.override(model=FunctionModel(s.model)),
        TestClient(api.create_app(s.path)) as c,
    ):
        s.client = c
        s.start = c.post("/sessions", json={"mode": "create", "recipe": "druid"}).json()
        s.url = "/sessions/" + s.start["id"]
        s.original = s.export()
        yield s


@pytest.mark.parametrize(
    "first, diagnostic", [(MALFORMED, "width int_type"), (BAD, "missing buff")]
)
def test_repair_is_revalidated_and_reviewed_once(scenario, first, diagnostic):
    s = scenario
    s.replies = [first, GOOD]
    r = s.post()
    assert r.status_code == 200, r.text
    before, after = s.calls
    assert before[1] and not after[1]
    validation = after[0].pop("validation")
    assert diagnostic in validation["issue"]
    assert validation["action"] == "edit" and validation["target"] == "root"
    assert validation.get("rejected_model_design") == (BAD["design"] if first == BAD else None)
    assert after[0]["capabilities"].pop("choices") is False
    assert after[0] == before[0] and "private-marker" not in str(after)
    view = r.json()
    assert s.export() == s.original and view["revision"] == 0
    assert len(view["messages"]) == len(s.start["messages"]) + 2
    assert view["pending"] and s.post().json() == view
    assert len(s.calls) == 2
    accepted = s.client.post(
        s.url + "/decisions",
        json=dict(base_revision=0, proposal_id=view["pending"]["id"], accept=True),
    ).json()
    assert accepted["summary"]["width"] == 64 and accepted["revision"] == 1
    assert s.query("SELECT tokens,micros,settled FROM charges") == [(300, 200, 1)]
    assert s.query(
        "SELECT outcome, requests FROM assisted_traces JOIN assisted_repairs USING(trace_id)"
    ) == [("propose", 2)]


@pytest.mark.parametrize("turn", [GOOD, MALFORMED])
def test_unapproved_substitution_requires_an_answer(scenario, turn):
    scenario.replies = [turn | dict(unmet_request="The requested sound cannot be added.")]
    view = scenario.post().json()
    assert "requested sound" in str(view["messages"][-1])
    assert not view["pending"] and scenario.export() == scenario.original
    assert len(scenario.calls) == 1


def test_incompatible_reminder_cannot_be_repaired_into_a_different_effect(scenario):
    scenario.replies = [edit(visibility="active", glow_when_missing=True), GOOD]
    view = scenario.post().json()
    assert "Glow when missing" in str(view["messages"][-1])
    assert not view["pending"] and scenario.export() == scenario.original
    assert len(scenario.calls) == 1


def test_shared_repair_captures_both_model_attempts(scenario, monkeypatch):
    monkeypatch.setenv("LANGSMITH_API_KEY", "synthetic")
    monkeypatch.setenv("AURAGOBLIN_LANGSMITH_PROJECT", "sandbox")
    monkeypatch.setattr(api.monitoring, "flush", lambda path: 0)
    response = scenario.client.post(
        scenario.url + "/turns", json=TURN | dict(share=True, share_langsmith=True)
    )
    assert response.status_code == 200
    ((payload,),) = scenario.query("SELECT payload FROM langsmith_payloads")
    data = json.loads(payload)
    first, second = data["spans"]
    assert first["kind"] == second["kind"] == "llm"
    assert "missing buff" in str(second["inputs"]["messages"])
    assert data["reply"]["design"]["size"]["width"] == 64


def test_repair_may_ask_for_clarification(scenario):
    s = scenario
    s.replies = [
        BAD,
        dict(
            kind="ask",
            question="Should the timer remain visible?",
            choices=[dict(label="Proceed", design=GOOD["design"])],
        ),
    ]
    answer = s.post().json()
    assert (
        not answer["pending"]
        and answer["messages"][-1]["text"] == "Should the timer remain visible?"
    )
    assert not answer["answers"] and not answer["answer_id"]
    assert s.export() == s.original


@pytest.mark.parametrize(
    "replies,status",
    [
        ([BAD, BAD], 422),
        ([MALFORMED, MALFORMED], 503),
        (["lookup", BAD], 422),
        ([BAD, GOOD | {"base_revision": 1}], 409),
        ([BAD, GOOD | {"design": {"type": "copy"}}], 422),
        ([MALFORMED, GOOD | {"design": {"type": "copy"}}], 422),
    ],
)
def test_invalid_repair_or_used_lookup_keeps_export_and_settles_both_calls(
    scenario, replies, status
):
    s = scenario
    s.replies = replies
    r = s.post()
    assert r.status_code == status and "private-marker" not in r.text
    s.unchanged()
    assert len(s.calls) == 2
    assert s.query("SELECT tokens,micros,settled FROM charges") == [(300, 200, 1)]
    assert s.query("SELECT count(*) FROM assisted_repairs") == [(int(replies[0] != "lookup"),)]


@pytest.mark.parametrize("scenario", [ai.RESERVE + ai.FOLLOWUP - 1], indirect=True)
def test_insufficient_repair_allowance_keeps_original(scenario):
    assert scenario.post().status_code == 422
    scenario.unchanged()
    assert len(scenario.calls) == 1
    assert scenario.query("SELECT tokens,micros,settled FROM charges") == [(150, 100, 1)]


@pytest.mark.parametrize(
    "reply,status",
    [
        (BAD | {"base_revision": 42}, 409),
        (MALFORMED | {"base_revision": 42}, 503),
        (edit(lua="private-marker"), 503),
        (edit(native={"private-marker": True}), 503),
        (edit(load={"private-marker": True}), 503),
    ],
)
def test_stale_or_unknown_writes_never_repair(scenario, reply, status):
    scenario.replies = [reply]
    assert scenario.post().status_code == status
    scenario.unchanged()
    assert len(scenario.calls) == 1


def test_deadline_covers_both_attempts_and_preserves_unknown_cost(scenario, monkeypatch):
    monkeypatch.setattr(api, "TURN_TIMEOUT", 0.45)
    scenario.replies = [BAD, "timeout"]
    assert scenario.post().status_code == 503
    scenario.unchanged()
    assert len(scenario.calls) == 2
    assert scenario.query("SELECT tokens,settled FROM charges") == [(ai.RESERVE + ai.FOLLOWUP, 0)]
    assert scenario.query(
        "SELECT outcome FROM assisted_traces JOIN assisted_repairs USING(trace_id)"
    ) == [("timeout",)]


@pytest.mark.parametrize("when", [1, 2])
def test_expired_flight_cannot_spend_again_or_publish(scenario, when):
    def expire():
        with closing(sqlite3.connect(scenario.path)) as db, db:
            db.execute("UPDATE flights SET expires=0")
        return BAD if when == 1 else GOOD

    scenario.replies[when - 1] = expire
    assert scenario.post().status_code == 409
    scenario.unchanged()
    assert len(scenario.calls) == when
    assert scenario.query("SELECT outcome FROM assisted_traces") == [("expired",)]
