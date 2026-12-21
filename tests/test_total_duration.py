"""Modern aura matching by total duration, independent of spell and timer settings."""

import asyncio
import json

import pytest
from pydantic import ValidationError

from aura_goblin import catalogue
from aura_goblin import inference as ai
from aura_goblin.codec import decode
from aura_goblin.design import DurationAura
from aura_goblin.editing import Caster, check_icon_edit, trigger_kind, trigger_of
from aura_goblin.serialization import AuraError
from aura_goblin.workspace import Decision, Start, Workspace


def test_discover_duration_trigger():
    (entry,) = catalogue.discover("trigger", "total duration")["matches"]
    assert entry["via"] == "match_by_duration" and entry["create"] == "duration_aura"
    assert entry["inputs"]["operator"]["enum"] == ["=", "<=", ">="]
    assert entry["inputs"]["seconds"]["exclusiveMinimum"] == 0
    assert "Approximate" in entry["restriction"]


def timed(seconds=17.5, operator="=", **settings):
    return dict(
        type="duration_aura",
        aura_type="buff",
        unit="target",
        caster="mine",
        match_by_duration=dict(operator=operator, seconds=seconds),
        **settings,
    )


def propose(state, **design):
    proposal = ai.Propose.model_validate(dict(base_revision=state.revision, design=design))
    ai.handle_reply(state, ai.context(state, "Use my supplied duration."), proposal)


def accept(state):
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


@pytest.mark.parametrize("operator", ["=", "<=", ">="])
@pytest.mark.parametrize(
    "display", [None, {"type": "bar"}, {"type": "text", "format": "remaining"}]
)
def test_total_duration_from_blank_and_followup_preserves_other_fields(operator, display):
    state = Workspace.start(Start(mode="create"))
    propose(
        state,
        type="create",
        icons=[timed(operator=operator, display=display, load={"combat": True})],
    )
    assert "Approximate match" in " ".join(state.pending.changes)
    row = accept(state)["d"]
    t = trigger_of(row)
    assert (
        t["secretUseTotal"] and t["secretTotalOperator"] == operator and t["secretTotal"] == "17.5"
    )
    assert (
        t["unit"] == "target"
        and t["debuffType"] == "HELPFUL"
        and t["nativeFilters"] == {"PLAYER": True}
    )
    assert (
        t["secretShowOn"] == "showOnActive" and not t["secretUseSpellIDs"] and not t["auraspellids"]
    )
    reopened = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    assert (
        "match_by_duration"
        in json.loads(ai.context(reopened, "Change duration"))["capabilities"]["selected_fields"]
    )
    propose(
        reopened, type="edit", target="root", match_by_duration=dict(operator=operator, seconds=32)
    )
    assert "32s" in " ".join(reopened.pending.changes)
    revised = accept(reopened)["d"]
    assert trigger_of(revised) == {**t, "secretTotal": "32"} and revised["load"] == row["load"]
    propose(reopened, type="edit", target="root", caster="any")
    assert trigger_of(accept(reopened)["d"]) == {
        k: v for k, v in trigger_of(revised).items() if k != "nativeFilters"
    }


def test_append_duration_with_remaining_time_glow_and_timer():
    state = Workspace.start(Start(mode="create", recipe="druid"))
    propose(
        state, type="extend", icons=[timed(25, glow_below=4, countdown=dict(visible=True, size=18))]
    )
    assert "Approximate match" in " ".join(state.pending.changes)
    row = accept(state)["c"][2]
    assert trigger_of(row)["secretTotal"] == "25"
    assert state.summary("node_3").glow == 4
    assert state.summary("node_3").countdown == "18 px"
    assert row["conditions"][1]["check"]["variable"] == "faAuraRemaining"


@pytest.mark.parametrize("bad", [0, -4, True, "13", float("inf"), float("nan")])
def test_duration_invalid_values(bad):
    with pytest.raises(ValidationError):
        DurationAura.model_validate(timed(bad))


@pytest.mark.parametrize(
    "patch",
    [
        {"spell": "id/12345"},
        {"visibility": "missing"},
        {"visibility": "always"},
        {"match_by_duration": {"operator": "<", "seconds": 10}},
    ],
)
def test_no_implicit_spell_or_visibility_fallback(patch):
    with pytest.raises(ValidationError):
        DurationAura.model_validate(timed() | patch)


def test_reject_mixed_or_unknown_filters_and_unapproved_duration_changes():
    state = Workspace.start(Start(mode="create"))
    propose(state, type="create", icons=[timed()])
    row = accept(state)["d"]

    def replace(**settings):
        return {
            **row,
            "triggers": {
                **row["triggers"],
                1: {**row["triggers"][1], "trigger": {**trigger_of(row), **settings}},
            },
        }

    for patch in [
        dict(secretTotal="0"),
        dict(secretTotal=True),
        dict(secretTotalOperator="!="),
        dict(secretUseSpellIDs=True),
        dict(auraspellids={1: "1234"}),
        dict(secretUseRankSpellIDs=True),
    ]:
        with pytest.raises(AuraError):
            trigger_kind(replace(**patch))
    with pytest.raises(AuraError, match="duration"):
        check_icon_edit(row, replace(secretTotal="33"), (Caster(op="set_caster", caster="mine"),))
    assert trigger_kind(replace(secretTotal=17.5)) == "spell"
    assert trigger_kind(replace(useExactSpellId=False)) == "spell"
    assert trigger_kind(replace(useExactSpellId=True)) == "spell"


def test_duration_cannot_change_an_item_timer():
    state = Workspace.start(Start(mode="create"))
    propose(
        state,
        type="create",
        icons=[dict(type="cooldown", source=dict(type="equipment_slot", slot=13), show="always")],
    )
    before = accept(state)
    with pytest.raises(AuraError):
        propose(state, type="edit", target="root", match_by_duration=dict(operator="=", seconds=20))
    assert not state.pending and decode(state.export_paste()) == before


def test_live_duration_without_spell_or_name_lookup(pytestconfig):
    if not pytestconfig.getoption("--m1-live"):
        pytest.skip("Opt in with --m1-live")
    state = Workspace.start(Start(mode="create"))
    agent = ai.configured()
    assert agent
    prompt = ai.context(
        state,
        "Create an icon while I have any buff lasting exactly 27 seconds in total. Any caster. Match by duration alone, no specific spell.",
    )
    response = asyncio.run(agent.respond(prompt))
    ai.handle_reply(state, prompt, response.reply, response.hits)
    assert state.pending and not response.hits
    t = trigger_of(accept(state)["d"])
    assert t["secretTotalOperator"] == "=" and t["secretTotal"] == "27"
    assert t["unit"] == "player" and t["debuffType"] == "HELPFUL" and "nativeFilters" not in t
    assert not t["secretUseSpellIDs"] and not t["auraspellids"]
