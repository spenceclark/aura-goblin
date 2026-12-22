"""A duration clarification cannot approve replacing one display with two."""

import asyncio
import json
from pathlib import Path

import pytest

from aura_goblin import inference as ai
from aura_goblin.codec import decode
from aura_goblin.editing import trigger_of
from aura_goblin.workspace import Decision, Message, Start, Workspace

REQUEST = "Give me one countdown bar for Power Word: Shield on me, then switch that same bar to Weakened Soul when the shield goes away."
FOLLOWUP = "Use the 15 second option and any verified flags."


def followup_state():
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, REQUEST)
    state.messages.append(Message(role="user", text=REQUEST))
    ai.handle_reply(
        state,
        prompt,
        ai.Ask(question="Match by the 15 second duration? Other debuffs can match."),
        (
            ai.gamedata.Hit(
                "spell",
                "Weakened Soul",
                6788,
                debuff=True,
                duration_ms=15000,
                aura_secrecy_flag="unmarked",
                dispel_type="none",
            ),
        ),
    )
    return state


def pair():
    display = dict(type="bar", progress="remaining", time_text={"size": 14})
    return dict(
        type="create",
        group_name="Independent bars",
        layout={"direction": "column"},
        icons=[
            dict(
                type="aura",
                spell="priest/Power Word: Shield",
                unit="player",
                caster="any",
                aura_type="buff",
                display_name="Shield",
                display=display,
                load={"class": "clear"},
            ),
            dict(
                type="duration_aura",
                aura_type="debuff",
                unit="player",
                caster="any",
                match_by_duration={"operator": "=", "seconds": 15},
                display_name="15s debuff",
                display=display,
            ),
        ],
    )


def check_bars(paste):
    doc = decode(paste)
    shield, debuff = doc["c"][1], doc["c"][2]
    assert shield["yOffset"] != debuff["yOffset"]
    for row in (shield, debuff):
        assert row["regionType"] == "aurabar" and row["inverse"] is False
        assert not row["load"] and row["subRegions"][3]["text_text"] == "%p"
        assert trigger_of(row)["secretShowOn"] == "showOnActive"
    assert len(trigger_of(shield)["auraspellids"]) > 1
    match = trigger_of(debuff)
    assert match["debuffType"] == "HARMFUL" and match["secretTotalOperator"] == "="
    assert match["secretTotal"] == "15" and not match["auraspellids"]


def test_layered_sample_keeps_both_timers_independent():
    sample = Path(__file__).parents[1] / "examples" / "shield-over-15s-debuff.txt"
    state = Workspace.start(Start(mode="edit", paste=sample.read_text().strip()))
    doc = decode(state.export_paste())
    assert not doc["d"].get("sharedFrameLevel")
    lower, upper = doc["c"][1], doc["c"][2]
    assert trigger_of(lower)["secretTotal"] == "15" and trigger_of(lower)["debuffType"] == "HARMFUL"
    assert "17" in trigger_of(upper)["auraspellids"].values()
    assert upper["backgroundColor"][4] == upper["barColor"][4] == 1
    assert all(
        lower[k] == upper[k]
        for k in ("xOffset", "yOffset", "width", "height", "anchorPoint", "selfPoint")
    )
    for bar in (lower, upper):
        assert not bar["load"] and trigger_of(bar)["secretShowOn"] == "showOnActive"


def test_two_bars_require_a_separate_choice():
    state = followup_state()
    prompt = ai.context(state, FOLLOWUP)
    data = json.loads(prompt)
    assert data["previous"][0]["text"] == REQUEST
    assert data["open_request"]["duration_options"][0]["match_by_duration"]["seconds"] == 15
    assert "cannot switch" in data["capabilities"]["aura_timers"]
    result = ai.Response.model_validate(
        dict(
            result=dict(
                kind="propose",
                base_revision=0,
                unmet_request="Separate bars can appear together.",
                design=pair(),
            )
        )
    )
    ai.handle_reply(state, prompt, result.result)
    assert state.empty and not state.pending
    assert "Separate bars" in state.messages[-1].text
    agree = "Yes, two independent bars are fine."
    ai.handle_reply(
        state,
        ai.context(state, agree),
        ai.Propose.model_validate(dict(base_revision=0, design=pair())),
    )
    assert state.pending and "Approximate" in str(state.pending.changes)
    state.decide(Decision(base_revision=0, proposal_id=state.pending.id, accept=True))
    check_bars(state.export_paste())
    sample = Path(__file__).parents[1] / "examples" / "shield-and-15s-debuff-bars.txt"
    check_bars(Workspace.start(Start(mode="edit", paste=sample.read_text().strip())).export_paste())


@pytest.mark.parametrize("followup", [False, True])
def test_single_bar_switch_needs_consent(followup, pytestconfig):
    state = followup_state() if followup else Workspace.start(Start(mode="create"))
    prompt = ai.context(state, FOLLOWUP if followup else REQUEST)
    if pytestconfig.getoption("--m1-live"):
        provider = ai.configured()
        assert provider
        result = asyncio.run(provider.respond(prompt))
        assert isinstance(result.reply, ai.Ask | ai.Explain)
        ai.handle_reply(state, prompt, result.reply, result.hits)
    else:
        ai.handle_reply(
            state,
            prompt,
            ai.Ask(
                question="One bar cannot switch between auras. Use two independent bars?",
                choices=[ai.Choice.model_validate(dict(label="Use separate bars", design=pair()))],
            ),
        )
        assert len(state.choices) == 1
    assert state.empty and not state.pending
    assert "bar" in state.messages[-1].text.lower()
