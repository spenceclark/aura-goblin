"""Aura or cooldown is asked first whenever the player names a spell with neither."""

import pytest

from aura_goblin import inference as ai
from aura_goblin.editing import AddAura, TrackSpell
from aura_goblin.paladin import seal_icon
from aura_goblin.workspace import Message, Start, Workspace


def propose(*ops):
    return ai.Propose(base_revision=0, operations=list(ops), rationale="x")


@pytest.mark.parametrize(
    ("text", "reply", "label"),
    [
        (
            "add judgement icon next to it",
            ai.Ask(question="Your own Judgement debuff or any Paladin's?"),
            "Judgement's debuffs",
        ),
        (
            "add a Power Word: Shield icon",
            propose(AddAura(op="add_aura", spell="priest/Power Word: Shield")),
            "Power Word: Shield as an aura",
        ),
        (
            "track Corruption",
            propose(
                TrackSpell(
                    op="track_spell", spell="warlock/Corruption", unit="target", caster="mine"
                )
            ),
            "Corruption as an aura",
        ),
    ],
)
def test_a_bare_spell_name_gets_the_aura_or_cooldown_question(text, reply, label):
    state = Workspace.start(Start(mode="create", recipe="seal"))
    result = ai.clarify(state, text, reply)
    assert isinstance(result, ai.Ask) and label in result.question
    assert "cooldown" in result.question


@pytest.mark.parametrize(
    "text",
    [
        "add my Judgement cooldown next to it",
        "add Blessing of Might on me",
        "show Corruption on my target and hide it when it drops off",
        "add Judgement, only when it is ready",
    ],
)
def test_words_that_settle_it_leave_the_reply_alone(text):
    state = Workspace.start(Start(mode="create", recipe="seal"))
    reply = propose(AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown"))
    assert ai.clarify(state, text, reply) is reply


def test_an_answer_to_the_question_is_not_asked_again_and_imports_are_left_alone():
    state = Workspace.start(Start(mode="create", recipe="seal"))
    state.ai_history = [
        Message(role="user", text="add judgement icon"),
        Message(
            role="assistant", text="Track Judgement's debuffs on your target, or its cooldown?"
        ),
    ]
    reply = propose(AddAura(op="add_aura", spell="paladin/Judgement", unit="target"))
    assert ai.clarify(state, "the first one", reply) is reply
    single = Workspace.start(Start(mode="edit", paste=seal_icon()))
    ask = ai.Ask(question="Which one?")
    assert ai.clarify(single, "add judgement icon", ask) is ask
