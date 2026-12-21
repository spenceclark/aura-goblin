"""Session recall survives edits. Permissions remain local to a selection and revision."""

import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient

from aura_goblin import inference as ai
from aura_goblin.api import create_app
from aura_goblin.codec import decode, encode
from aura_goblin.recipes import group_preset
from aura_goblin.serialization import AuraError
from aura_goblin.workspace import Decision, Navigate, Start, Turn, Workspace


def reload_state(state):
    return Workspace.model_validate_json(state.model_dump_json())


def fresh():
    return Workspace.start(Start(mode="create"))


def reply(state, text, result):
    prompt = ai.context(state, text)
    assert len(prompt.encode()) <= ai.MAX_CONTEXT
    ai.handle_reply(state, prompt, result)
    return json.loads(prompt)


def decide(state, accept=True):
    state.decide(
        Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=accept)
    )


def resize(target, width):
    return dict(type="edit", target=target, size=dict(width=width, height=width))


def offer(state, width=60):
    reply(
        state,
        "Make this larger",
        ai.Ask.model_validate(
            dict(
                question="Use this size?",
                choices=[dict(label="Yes, use it", design=resize(state.selected, width))],
            )
        ),
    )
    return state.view("session").answer_id


def test_open_request_and_concrete_player_answers_survive_unrelated_turns_and_reload():
    state = fresh()
    task = "Track Rejuvenation and my item cooldown, using one row."
    reply(state, task, ai.Ask(question="Who can cast the buff?"))
    reply(state, "Only me", ai.Ask(question="Which item?"))
    reply(state, "Item 867530", ai.Ask(question="How big?"))
    # Intervening explanations leave the design question open.
    for n in range(7):
        reply(state, f"What about option {n}?", ai.Explain(answer="It is optional."))
        state = reload_state(state)
    prompt = json.loads(ai.context(state, "Both 54 px"))
    assert len(prompt["previous"]) == 4
    assert task not in str(prompt["previous"])
    assert prompt["open_request"] == {
        "request": task,
        "question": "How big?",
        "clarifications": [
            {"question": "Who can cast the buff?", "reply": "Only me"},
            {"question": "Which item?", "reply": "Item 867530"},
        ],
    }
    assert "druid/Rejuvenation" in {s["key"] for s in prompt["spells"]}
    assert 867530 in prompt["capabilities"]["exact_item_ids"]
    icons = [
        dict(type="aura", spell="druid/Rejuvenation", unit="player", caster="mine"),
        dict(type="cooldown", source=dict(type="item", item_id=867530), show="cooldown"),
    ]
    draft = dict(
        type="create",
        icons=[icon | dict(size=dict(width=54, height=54)) for icon in icons],
        layout=dict(direction="row"),
    )
    reply(state, "Both 54 px", ai.Propose.model_validate(dict(base_revision=0, design=draft)))
    state = reload_state(state)
    decide(state)
    after = json.loads(ai.context(state, "How does that look?"))
    assert "open_request" not in after
    assert after["previous"][-2]["text"] == "Both 54 px"
    assert after["group"][1]["width"] == after["group"][2]["width"] == 54
    assert any(turn["user"] == "Only me" for turn in after["memory"])
    assert after["group"][2]["source"]["item_id"] == 867530


def test_model_words_do_not_grant_permissions_and_new_topics_retire_old_sources():
    state = fresh()
    reply(state, "Track item 771122 and Renew", ai.Ask(question="Or Judgement and 993311?"))
    for n in range(8):
        reply(state, f"Question {n}", ai.Ask(question="Could we use 993311 instead?"))
    assert len(state.open_request.replies) == 6
    assert state.open_request.replies[0].reply == "Question 0"
    prompt = json.loads(ai.context(reload_state(state), "Another question"))
    assert 771122 in prompt["capabilities"]["exact_item_ids"]
    assert 993311 not in prompt["capabilities"]["exact_item_ids"]
    assert "paladin/Judgement" not in {s["key"] for s in prompt["spells"]}
    reply(state, "Use Corruption instead", ai.Ask(question="Caster?", new_request=True))
    prompt = ai.context(state, "Mine")
    data = json.loads(prompt)
    assert "771122" in str(data.pop("memory"))
    assert "771122" not in str(data) and "Renew" not in str(data) and "993311" not in str(data)
    assert "warlock/Corruption" in prompt
    reply(state, "Never mind", ai.Explain(answer="Okay.", close_request=True))
    assert state.open_request is None
    data = json.loads(ai.context(state, "What's possible?"))
    assert data.pop("memory")[-1]["outcome"] == "closed"
    assert "Corruption" not in str(data)


def test_closed_or_undone_request_cannot_offer_its_item_or_spell_again():
    state = fresh()
    task = "Track Renew or 813333"
    reply(state, task, ai.Ask(question="Which one?"))
    draft = ai.Propose.model_validate(
        dict(
            base_revision=0,
            design=dict(
                type="create",
                icons=[dict(type="aura", unit="player", caster="any", spell="priest/Renew")],
            ),
        )
    )
    reply(state, "The first", draft)
    decide(state, accept=False)
    state = reload_state(state)
    data = json.loads(ai.context(state, "Try again"))
    assert not data["previous"] and "open_request" not in data
    assert data.pop("memory")[-1]["outcome"] == "discarded"
    assert "Renew" not in str(data) and 813333 not in data["capabilities"]["exact_item_ids"]
    with pytest.raises(AuraError):
        reply(state, "Try again", draft)
    reply(state, task, draft)
    decide(state)
    data = json.loads(ai.context(state, "What changed?"))
    assert 813333 not in data["capabilities"]["exact_item_ids"]
    reply(state, "Also add 713333", ai.Ask(question="What size?"))
    state.navigate(Navigate(direction="undo", base_revision=1))
    data = json.loads(ai.context(state, "What changed?"))
    assert (
        not data["previous"] and not data["spells"] and not data["capabilities"]["exact_item_ids"]
    )
    state.navigate(Navigate(direction="redo", base_revision=2))
    data = json.loads(ai.context(reload_state(state), "What changed?"))
    assert "713333" in str(data.pop("memory")) and "713333" not in str(data)


def test_choice_bound_to_question_revision_and_selected_member():
    state = Workspace.start(Start(mode="edit", paste=group_preset("paladin")))
    state.select("node_2")
    first = offer(state)
    state = reload_state(state)
    assert first and state.view("session").answer_id == first
    request = Turn(
        turn_id="click",
        base_revision=0,
        text="Yes, use it",
        answer_id=first,
        selected_node="node_2",
    )
    with pytest.raises(AuraError):
        state.turn(request.model_copy(update={"selected_node": "node_3"}))
    assert state.selected == "node_2" and not state.pending
    second = offer(state, width=74)
    assert second and second != first
    with pytest.raises(AuraError):
        state.turn(request)
    with pytest.raises(AuraError):
        state.validate_turn(request.model_copy(update={"answer_id": second, "text": "Other"}))
    state.turn(request.model_copy(update={"answer_id": second}))
    assert not state.choices and state.view("session").answer_id is None
    state = reload_state(state)
    decide(state)
    assert state.summary().width == 74
    for n in range(5):
        reply(state, f"Why {n}?", ai.Explain(answer="It is your choice."))
    data = json.loads(ai.context(reload_state(state), "Which one?"))
    assert data["applied_choice"] == request.text
    assert data["selected_node"] == "node_2" and data["icon"]["size"]["width"] == 74
    state.select("node_3")
    assert "applied_choice" not in json.loads(ai.context(state, "Which one?"))


def test_selection_change_expires_dialogue_and_stale_reply():
    state = Workspace.start(Start(mode="edit", paste=group_preset("paladin")))
    state.select("node_2")
    offer(state)
    previous = ai.context(state, "Turn it green")
    state.select("node_3")
    assert not state.choices and not state.open_request and not state.ai_history
    data = json.loads(ai.context(state, "How large?"))
    assert data["memory"][-1]["user"] == "Make this larger"
    assert data["memory"][-1]["target"] == "node_2" and data["selected_node"] == "node_3"
    with pytest.raises(AuraError):
        ai.handle_reply(state, previous, ai.Explain(answer="Wrong display"))
    assert state.selected == "node_3"


def test_selected_uid_follows_reorder_history_and_browser_selection_without_sending_names():
    data = decode(group_preset("paladin"))
    first = {**data["c"][1], "id": "private-character-113"}
    paste = encode({**data, "c": {**data["c"], 1: first}})
    state = Workspace.start(Start(mode="edit", paste=paste))
    state.select("node_2")
    reply(
        state,
        "Move this one to second place",
        ai.Propose.model_validate(
            dict(base_revision=0, design=dict(type="reorder", target="node_2", position=2))
        ),
    )
    assert "private-character-113" in str(state.pending.changes)
    decide(state)
    assert state.selected == "node_3"
    assert "private-character-113" not in ai.context(state, "Which one?")
    state.navigate(Navigate(direction="undo", base_revision=1))
    assert state.selected == "node_2"
    state.navigate(Navigate(direction="redo", base_revision=2, selected_node="node_3"))
    assert state.selected == "node_2"


def test_older_sessions_keep_local_messages_without_resending_unscoped_reviews():
    data = fresh().model_dump(exclude={"open_request", "answer_id"})
    data["messages"] = data["ai_history"] = [
        dict(role="user", text="Renew or item 923411"),
        dict(role="assistant", text="Display order: ImportedPlayerName"),
    ]
    state = Workspace.model_validate(data)
    assert state.messages[-1].text == "Display order: ImportedPlayerName"
    prompt = ai.context(state, "Start over")
    assert "ImportedPlayerName" not in prompt and "923411" not in prompt


def test_long_multibyte_history_cannot_displace_current_request_or_selected_settings():
    state = Workspace.start(Start(mode="edit", paste=group_preset("paladin")))
    state.select("node_2")
    reply(state, "Change my size", ai.Ask(question="How big?"))
    reply(state, "57 pixels", ai.Ask(question="What else?"))
    for n in range(5):
        reply(state, f"Option {n} " + "好 " * 560, ai.Explain(answer="好 " * 560))
    prompt = ai.context(state, "Show me")
    assert len(prompt.encode()) <= ai.MAX_CONTEXT
    data = json.loads(prompt)
    assert data["request"] == "Show me" and data["selected_node"] == "node_2"
    assert "57 pixels" in prompt and "Change my size" in prompt and "What else?" in prompt
    assert data["icon"]["size"] and "…" in str(data["memory"])
    assert "好 " * 560 not in prompt


def test_recall_retrieves_a_relevant_older_answer_after_many_turns():
    state = fresh()
    reply(
        state,
        "How can I narrow that bandage reminder?",
        ai.Explain(answer="Try a duration filter of 60 seconds."),
    )
    for index in range(55):
        reply(state, f"Other setting {index}", ai.Explain(answer="An unrelated description. " * 12))
    data = json.loads(ai.context(reload_state(state), "What was your bandage suggestion?"))
    assert any("60 seconds" in m["assistant"] for m in data["memory"])
    assert data["previous"][-2]["text"] == "Other setting 54"
    assert "memory" not in json.loads(ai.context(fresh(), "What was your bandage suggestion?"))


def test_applied_and_discarded_turns_survive_selection_undo_and_reload():
    state = Workspace.start(Start(mode="edit", paste=group_preset("paladin")))
    state.select("node_2")
    reply(
        state,
        "What size should my shield use?",
        ai.Explain(answer="Try 54 pixels for readability."),
    )
    reply(
        state,
        "Make it 62 instead",
        ai.Propose.model_validate(dict(base_revision=0, design=resize("node_2", 62))),
    )
    decide(state)
    reply(
        state,
        "Bigger again",
        ai.Propose.model_validate(dict(base_revision=1, design=resize("node_2", 74))),
    )
    decide(state, accept=False)
    state.navigate(Navigate(direction="undo", base_revision=1))
    state.select("node_3")
    data = json.loads(ai.context(reload_state(state), "Which size did you recommend?"))
    assert [m["outcome"] for m in data["memory"]] == ["explain", "applied", "discarded"]
    assert "54 pixels" in data["memory"][0]["assistant"]
    assert data["selected_node"] == "node_3" and not data["previous"]
    assert all(t["target"] == "node_2" for t in data["memory"])


def test_same_label_stale_click_never_calls_provider_or_overwrites_valid_choice(
    monkeypatch, tmp_path
):
    class Assistant:
        calls = 0

        async def respond(self, prompt):
            self.calls += 1
            ask = ai.Ask.model_validate(
                dict(
                    question="This size?",
                    choices=[dict(label="Yes", design=resize("root", 50 + self.calls))],
                )
            )
            return ai.Result(ask, 200, Decimal("0.0001"))

    assistant = Assistant()
    monkeypatch.setattr(ai, "configured", lambda: assistant)
    monkeypatch.setenv("AURAGOBLIN_DAILY_TOKENS", "60000")
    with TestClient(create_app(tmp_path / "chat.db")) as client:
        sid = client.post("/sessions", json=dict(mode="create", recipe="druid")).json()["id"]
        url = "/sessions/" + sid

        def send(text, turn_id, answer_id=None):
            return client.post(
                url + "/turns",
                json=dict(
                    text=text, turn_id=turn_id, base_revision=0, assisted=True, answer_id=answer_id
                ),
            )

        first = send("A", "a").json()["answer_id"]
        second = send("B", "b").json()["answer_id"]
        assert first and second and first != second
        assert send("Yes", "stale", first).status_code in (409, 422)
        assert client.get(url).json()["answer_id"] == second
        assert send("Yes", "new", second).json()["pending"]
        assert assistant.calls == 2
