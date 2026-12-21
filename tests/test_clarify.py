"""Assisted turns keep intent in structured model results, including local choices."""

import json

import pytest
from pydantic import ValidationError

from aura_goblin import inference as ai
from aura_goblin.codec import decode
from aura_goblin.editing import effects, timer_label, trigger_kind, visibility
from aura_goblin.recipes import RECIPES, group_preset
from aura_goblin.serialization import AuraError
from aura_goblin.workspace import Decision, Message, Navigate, Start, Turn, Workspace

CORRUPTION = dict(type="aura", spell="warlock/Corruption", unit="target", caster="mine")
READY = dict(type="cooldown", spell="paladin/Judgement", show="ready")


def fresh():
    return Workspace.start(Start(mode="create"))


def propose(**design):
    return ai.Propose.model_validate(dict(base_revision=0, design=design))


def approve(state):
    assert state.pending
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def test_choice_keeps_every_setting_through_reload_without_parsing_question_or_label():
    state = fresh()
    state.ai_history = [Message(role="user", text="A cooldown from the previous request")]
    prompt = ai.context(state, "Track Corruption and make the icon 64 pixels square")
    size = dict(width=64, height=64)
    question = ai.Ask.model_validate(
        dict(
            question="Which version?",
            choices=[
                dict(
                    label="The first one",
                    design=dict(type="create", icons=[CORRUPTION | dict(size=size)]),
                ),
                dict(
                    label="The second",
                    design=dict(
                        type="create",
                        icons=[
                            dict(
                                type="cooldown",
                                spell="warlock/Corruption",
                                show="always",
                                size=size,
                            )
                        ],
                    ),
                ),
            ],
        )
    )
    ai.handle_reply(state, prompt, question)
    assert state.messages[-1].text == question.question
    assert state.view("session").model_dump()["answers"] == [
        {"label": "The first one"},
        {"label": "The second"},
    ]
    for choice, kind in [("The first one", "spell"), ("The second", "cooldown")]:
        restored = Workspace.model_validate_json(state.model_dump_json())
        restored.turn(Turn(text=choice, turn_id="1", base_revision=0))
        assert not restored.choices and restored.revision == 0
        icon = approve(restored)["d"]
        assert icon["width"] == icon["height"] == 64 and trigger_kind(icon) == kind


def test_no_language_override_on_a_model_proposal():
    state = fresh()
    prompt = ai.context(state, "Corruption")
    ai.handle_reply(state, prompt, propose(type="create", icons=[CORRUPTION]))
    assert state.pending and not state.choices


@pytest.mark.parametrize("key", ["id/1234321", "paladin/Judgement"])
@pytest.mark.parametrize("as_choice", [True, False])
@pytest.mark.parametrize("action", ["create", "extend"])
def test_spell_must_come_from_the_offered_context(key, as_choice, action):
    state = (
        fresh()
        if action == "create"
        else Workspace.start(Start(mode="edit", paste=group_preset("paladin")))
    )
    prompt = ai.context(state, "Show Corruption on my target")
    reply = propose(type=action, icons=[CORRUPTION, READY | dict(spell=key)])
    if as_choice:
        reply = ai.Ask(question="Which?", choices=[ai.Choice(label="One", design=reply.design)])
    with pytest.raises(AuraError, check=lambda error: "offered" in str(error)):
        ai.handle_reply(state, prompt, reply)
    assert not state.pending and not state.choices and state.revision == 0


def test_group_design_is_one_reviewable_undoable_revision():
    state = fresh()
    prompt = ai.context(state, "A grid with Corruption, Judgement, Renew and Moonfire")
    reply = propose(
        type="create",
        position=dict(x=20, y=-80),
        layout=dict(direction="grid", columns=2, spacing=8),
        icons=[
            CORRUPTION | dict(size=dict(width=64, height=64), glow_below=7),
            READY | dict(size=dict(width=32, height=40)),
            dict(
                type="aura",
                spell="priest/Renew",
                unit="player",
                caster="any",
                size=dict(width=52, height=50),
                visibility="always",
                glow_below=9,
                countdown=dict(size=22, red_below=2),
            ),
            CORRUPTION | dict(spell="druid/Moonfire", glow_below=3),
        ],
    )
    ai.handle_reply(state, prompt, reply)
    assert state.empty and state.pending
    restored = Workspace.model_validate_json(state.model_dump_json())
    hud = approve(restored)
    assert (hud["d"]["xOffset"], hud["d"]["yOffset"]) == (20, -80)
    rows = hud["c"]
    assert len(rows) == 4 and effects(rows[1]) == (7, None) and rows[1]["width"] == 64
    assert trigger_kind(rows[2]) == "cooldown" and rows[2]["width"] == 32
    assert rows[3]["height"] == 50 and visibility(rows[3]) == "always"
    assert effects(rows[3]) == (9, 2) and timer_label(rows[3]) == "22 px"
    # Both rows start at x=-32. The second row starts 8 px below the first.
    assert (rows[3]["xOffset"], rows[3]["yOffset"]) == (-6, -65)
    assert effects(rows[4]) == (3, None) and (rows[4]["xOffset"], rows[4]["yOffset"]) == (52, -65)
    restored.navigate(Navigate(direction="undo", base_revision=1))
    assert restored.empty


def test_invalid_later_member_aborts_entire_design():
    state = fresh()
    prompt = ai.context(state, "Judgement and Corruption")
    with pytest.raises(AuraError, check=lambda error: "missing" in str(error)):
        ai.handle_reply(
            state,
            prompt,
            propose(
                type="create", icons=[READY, CORRUPTION | dict(visibility="missing", glow_below=6)]
            ),
        )
    assert state.revision == 0 and not state.pending and len(state.versions) == 1


def test_context_describes_text_and_import_capabilities():
    state = Workspace.start(Start(mode="edit", paste=RECIPES["seal"]()))
    prompt = ai.context(state, "Hide label")
    data = json.loads(prompt)
    assert data["icon"]["label"] and data["icon"]["name"]
    assert "label" in data["capabilities"]["selected_fields"]
    assert set(data["capabilities"]["designs"]) == {"edit", "copy"}
    ai.handle_reply(state, prompt, propose(type="edit", target="root", label=False))
    approve(state)
    assert json.loads(ai.context(state, "Is the label visible?"))["icon"]["label"] is False


def test_wrong_icon_fields_and_legacy_commands_are_rejected():
    with pytest.raises(ValidationError):
        propose(type="create", icons=[READY | dict(caster="any")])
    with pytest.raises(ValidationError):
        ai.Propose.model_validate(dict(base_revision=0, operations=[{"op": "make_copy"}]))


@pytest.mark.parametrize(
    "text", ["!FA:2!abc", "!wa:2!xyz", "aura_env", "Function   (", "SK-OR-secret", "a" * 90]
)
def test_untrusted_payloads_blocked_before_inference(text):
    state = fresh()
    with pytest.raises(AuraError):
        state.validate_turn(Turn(text=text, turn_id="safe-id", base_revision=0, assisted=True))


def test_import_rejects_replacement_even_with_a_well_formed_design():
    state = Workspace.start(Start(mode="edit", paste=RECIPES["seal"]()))
    with pytest.raises(AuraError, check=lambda error: "unavailable" in str(error)):
        ai.handle_reply(
            state, ai.context(state, "Corruption"), propose(type="create", icons=[CORRUPTION])
        )
    assert state.pending is None


def test_inapplicable_setting_cannot_be_silently_dropped_from_edit():
    state = Workspace.start(Start(mode="edit", paste=RECIPES["seal"]()))
    reply = propose(type="edit", target="root", size=dict(width=32, height=32), show="ready")
    with pytest.raises(AuraError):
        ai.handle_reply(state, ai.context(state, "Change size and readiness"), reply)
    assert state.pending is None
