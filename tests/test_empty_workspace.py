"""Free chat starts before a document exists. The first creation is reviewable."""

import asyncio
import json
from collections import Counter
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from aura_goblin import inference as ai
from aura_goblin.api import create_app
from aura_goblin.codec import decode
from aura_goblin.editing import effects, trigger_kind
from aura_goblin.serialization import AuraError, equal
from aura_goblin.spells import catalog
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

READY = dict(type="cooldown", spell="paladin/Judgement", show="ready")
BUFF = dict(
    type="aura",
    spell="paladin/Blessing of Might",
    unit="player",
    caster="any",
    visibility="active",
    glow_below=7,
)


def proposal(*icons, kind="create", revision=0, **settings):
    return ai.Propose.model_validate(
        dict(
            base_revision=revision,
            design=dict(type=kind, icons=list(icons), **settings),
        )
    )


def test_empty_chat_then_first_icon_and_extension(tmp_path, monkeypatch):
    class Assistant:
        calls = []

        async def respond(self, prompt):
            self.calls.append(json.loads(prompt))
            replies = [
                ai.Ask(question="Which spell should we start with?"),
                ai.Ask(
                    question="When should it show?",
                    choices=[ai.Choice(label="When ready", design=proposal(READY).design)],
                ),
                proposal(BUFF, kind="extend", revision=1),
            ]
            return ai.Result(replies[len(self.calls) - 1], 300, Decimal("0.00001"))

    assistant = Assistant()
    monkeypatch.setattr(ai, "configured", lambda: assistant)
    monkeypatch.setenv("AURAGOBLIN_DAILY_TOKENS", "30000")
    with TestClient(create_app(tmp_path / "chat.db")) as c:
        blank = c.post("/sessions", json={"mode": "create"}).json()
        assert blank["empty"] and blank["summary"] is None and blank["addon"] is None
        assert not blank["nodes"] and not blank["messages"] and not blank["changes"]
        url = "/sessions/" + blank["id"]
        assert c.get(url).json() == blank

        def send(text, turn, revision=0):
            response = c.post(
                url + "/turns",
                json=dict(text=text, turn_id=str(turn), base_revision=revision, assisted=True),
            )
            assert response.status_code == 200, response.text
            return response.json()

        def approve(view):
            response = c.post(
                url + "/decisions",
                json=dict(
                    base_revision=view["revision"], proposal_id=view["pending"]["id"], accept=True
                ),
            )
            assert response.status_code == 200, response.text
            return response.json()

        assert send("Help me design a HUD", 1)["empty"]
        assert assistant.calls[0]["icon"] is None
        assert not assistant.calls[0]["capabilities"]["selected_fields"]
        assert send("Start with my Judgement cooldown", 2)["answers"]
        assert assistant.calls[1]["capabilities"]["designs"] == ["create"]
        assert len(assistant.calls[1]["previous"]) == 2
        pending = send("When ready", 3)
        assert pending["empty"] and len(assistant.calls) == 2 and c.get(url).json() == pending
        assert c.post(url + "/export", json=dict(base_revision=0)).status_code == 422
        one = approve(pending)
        assert not one["empty"] and not one["nodes"]
        assert one["summary"]["recipe"] == "cooldown" and one["summary"]["y"] == -120
        first = decode(c.post(url + "/export", json=dict(base_revision=1)).json()["paste"])["d"]
        two = approve(send("Add Blessing of Might beside it", 4, 1))
        assert "extend" in assistant.calls[2]["capabilities"]["designs"]
        assert len(two["nodes"]) == 3 and two["revision"] == 2
        group = decode(c.post(url + "/export", json=dict(base_revision=2)).json()["paste"])
        assert equal(group["c"][1], {**first, "xOffset": 0, "yOffset": 0})
        assert effects(group["c"][2]) == (7, None)


def test_full_hud_in_one_message_discard_undo_redo_and_branch():
    state = Workspace.start(Start(mode="create"))
    request = "Create a grid with Judgement and Blessing of Might. " * 7
    prompt = ai.context(state, request)
    reply = proposal(
        READY,
        BUFF,
        READY,
        BUFF,
        READY,
        BUFF,
        READY,
        position=dict(x=14, y=-67),
        layout=dict(direction="grid", columns=3),
    )
    ai.handle_reply(state, prompt, reply)
    assert state.pending and state.empty and len(state.pending.changes) == 8
    state.decide(Decision(proposal_id=state.pending.id, base_revision=0, accept=False))
    assert state.empty and state.revision == 0 and not state.view("s").can_undo
    ai.handle_reply(state, prompt, reply)
    state.decide(Decision(proposal_id=state.pending.id, base_revision=0, accept=True))
    paste = state.export_paste()
    hud = decode(paste)
    assert hud["d"]["xOffset"] == 14 and hud["d"]["yOffset"] == -67
    assert len(hud["c"]) == 7 and trigger_kind(hud["c"][1]) == "cooldown"
    assert len({icon["uid"] for icon in hud["c"].values()}) == 7
    state.select("node_8")
    state.navigate(Navigate(base_revision=1, direction="undo"))
    assert state.empty and state.view("s").selected == "root" and state.view("s").can_redo
    with pytest.raises(AuraError):
        state.export_paste()
    state = Workspace.model_validate_json(state.model_dump_json())
    state.navigate(Navigate(base_revision=2, direction="redo"))
    assert state.export_paste() == paste
    state.navigate(Navigate(base_revision=3, direction="undo"))
    ai.handle_reply(state, ai.context(state, "Blessing of Might"), proposal(BUFF, revision=4))
    state.decide(Decision(proposal_id=state.pending.id, base_revision=4, accept=True))
    assert not state.view("s").can_redo and state.summary().spell == "Blessing of Might"


def test_blank_tool_schema_allows_conversation_and_only_genuine_creation():
    state = Workspace.start(Start(mode="create"))
    agent = ai.DeepSeek("offline-placeholder")
    schemas = []

    def respond(messages, info):
        (tool,) = info.output_tools
        schemas.append(tool.parameters_json_schema)
        return ModelResponse(
            parts=[ToolCallPart(tool.name, {"result": {"kind": "ask", "question": "Which spell?"}})]
        )

    async def exercise():
        with agent.agent.override(model=FunctionModel(respond)):
            for text in ("Hello", "Judgement"):
                await agent.respond(ai.context(state, text))

    asyncio.run(exercise())
    no_keys, with_keys = schemas
    # A player can still select equipment or an item without a spell match.
    limited = no_keys["$defs"]
    assert "Aura" not in limited and "Create" in limited
    assert "spell" not in limited["Cooldown"]["properties"]
    assert "source" in limited["Cooldown"]["required"]
    for owner in ("Choice", "Propose"):
        design = with_keys["$defs"][owner]["properties"]["design"]
        assert set(design["discriminator"]["mapping"]) == {"create"}
    assert "Edit" not in with_keys["$defs"]
    proposal_schema = with_keys["$defs"]["Propose"]
    assert set(proposal_schema["properties"]) == {
        "kind",
        "base_revision",
        "design",
        "unmet_request",
    }
    assert "unmet_request" in proposal_schema["required"]
    assert "glow_when_missing" in with_keys["$defs"]["Aura"]["properties"]
    [reminder] = [
        rule["then"]["properties"]
        for rule in with_keys["$defs"]["Aura"]["allOf"]
        if "glow_when_missing" in rule["if"].get("required", [])
    ]
    assert reminder["display"] is False
    for owner in ("Aura", "DurationAura"):
        blocked = with_keys["$defs"][owner]["properties"]["display"]["properties"]
        assert blocked["gradient"] is False and blocked["spark"] is False
        [timer] = [
            rule["then"]["properties"]
            for rule in with_keys["$defs"][owner]["allOf"]
            if rule["if"].get("required") == ["display"]
        ]
        assert timer["visibility"] == {"const": "active"}
        assert all(timer[k] is False for k in ("countdown", "native", "glow_below", "border"))
    assert limited["Cooldown"]["properties"]["display"]["properties"]["time_format"] is False
    assert reminder["visibility"]["enum"] == ["always", "missing"]
    assert "glow_when_missing" not in limited["Cooldown"]["properties"]
    with pytest.raises(AuraError):
        ai.handle_reply(state, ai.context(state, "Judgement"), proposal(READY, kind="extend"))
    assert state.empty and not state.pending


def test_maximum_hud_keeps_all_candidates_and_accepts_a_followup_edit():
    state = Workspace.start(Start(mode="create"))
    # Use distinct, unambiguous names so no slots are needed for alternate matches.
    counts = Counter(s.name for s in catalog().spells)
    spells = [
        s
        for s in catalog().spells
        if s.player_class == "DRUID" and counts[s.name] == 1 and not s.variant
    ][:23]
    prompt = ai.context(state, "Build a grid with " + ", ".join(s.name for s in spells))
    assert {s["key"] for s in json.loads(prompt)["spells"]} == {s.key for s in spells}
    design = proposal(*(READY | dict(spell=s.key) for s in spells), layout=dict(direction="grid"))
    ai.handle_reply(state, prompt, design)
    state.decide(Decision(proposal_id=state.pending.id, base_revision=0, accept=True))
    prompt = ai.context(state, "Resize the third icon to 66 pixels square")
    data = json.loads(prompt)
    assert data["selected_node"] == "node_1" and len(data["group"]) == 24
    assert "extend" not in data["capabilities"]["designs"]
    edit = ai.Propose.model_validate(
        dict(
            base_revision=1,
            design=dict(type="edit", target="node_4", size=dict(width=66, height=66)),
        )
    )
    ai.handle_reply(state, prompt, edit)
    state.decide(Decision(proposal_id=state.pending.id, base_revision=1, accept=True))
    assert state.node_views()[3].width == 66
