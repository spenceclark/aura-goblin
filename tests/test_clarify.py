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
            "your Judgement is on the target",
        ),
        (
            "add a Power Word: Shield icon",
            propose(AddAura(op="add_aura", spell="priest/Power Word: Shield")),
            "Power Word: Shield is on you or your target",
        ),
        (
            "track Corruption",
            propose(
                TrackSpell(
                    op="track_spell", spell="warlock/Corruption", unit="target", caster="mine"
                )
            ),
            "Corruption is on you or your target",
        ),
    ],
)
def test_a_bare_spell_name_gets_the_aura_or_cooldown_question(text, reply, label):
    state = Workspace.start(Start(mode="create", recipe="seal"))
    result = ai.clarify(state, text, reply)
    assert isinstance(result, ai.Ask) and label in result.question
    assert result.question.endswith(" again?")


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
            role="assistant",
            text="Should the icon show while your Judgement is on the target, or when you can cast Judgement again?",
        ),
    ]
    reply = propose(AddAura(op="add_aura", spell="paladin/Judgement", unit="target"))
    assert ai.clarify(state, "the first one", reply) is reply
    single = Workspace.start(Start(mode="edit", paste=seal_icon()))
    ask = ai.Ask(question="Which one?")
    assert ai.clarify(single, "add judgement icon", ask) is ask


@pytest.mark.parametrize(
    "text",
    [
        "add judgement next to it, I keep forgetting to refresh it",
        "remind me to press Judgement",
        "add judgement so I know when it runs out",
        "add Judgement for when I can use it again",
        "When I can cast it again",
    ],
)
def test_everyday_phrasing_settles_it_without_a_question(text):
    state = Workspace.start(Start(mode="create", recipe="seal"))
    reply = propose(AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown"))
    assert ai.clarify(state, text, reply) is reply


def test_one_click_answers_build_the_icon_without_the_model():
    from aura_goblin.codec import decode
    from aura_goblin.editing import recipe_of
    from aura_goblin.workspace import Turn

    state = Workspace.start(Start(mode="create", recipe="seal"))
    question = ai.clarify(state, "add judgement icon next to it", ai.Ask(question="Whose?"))
    assert isinstance(question, ai.Ask)
    labels = [a.label for a in state.answers]
    assert labels == ["While my Judgement is on the target", "When I can cast it again"]
    state.turn(Turn(text=labels[0], turn_id="1", base_revision=0, assisted=False))
    rows = decode(state.apply(state.proposal))["c"]
    assert recipe_of(rows[2]) == "judgement" and not state.answers

    fresh = Workspace.start(Start(mode="create", recipe="druid"))
    ai.clarify(fresh, "make an icon for Corruption", ai.Ask(question="Which?"))
    commands = [a.command for a in fresh.answers]
    assert commands == [
        "track warlock/Corruption as buff from any",
        "track warlock/Corruption as debuff from mine",
        "track warlock/Corruption as cooldown always",
    ]
    fresh.turn(Turn(text="When I can cast it again", turn_id="2", base_revision=0, assisted=False))
    icon = decode(fresh.apply(fresh.proposal))["d"]
    assert recipe_of(icon) == "cooldown"
