"""Native FA dispel and flag filters, independent of caster and duration."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic import ValidationError

from aura_goblin import aura_filters as filters
from aura_goblin import catalogue, gamedata
from aura_goblin import inference as ai
from aura_goblin.codec import decode
from aura_goblin.editing import Caster, check_icon_edit, trigger_kind, trigger_of
from aura_goblin.serialization import AuraError
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

TOTAL = {"operator": "=", "seconds": 27}
PROPERTIES = {
    "include_dispel_types": ["Magic", "Poison"],
    "exclude_dispel_types": ["Disease"],
    "aura_flags": {"CROWD_CONTROL": True, "isBossAura": False, "RAID_IN_COMBAT": False},
}


def timed(**overrides):
    return (
        dict(
            type="duration_aura",
            unit="player",
            aura_type="debuff",
            caster="any",
            match_by_duration=TOTAL,
            aura_filters=PROPERTIES,
        )
        | overrides
    )


def propose(state, **design):
    prompt = ai.context(state, "Use spell 25771 or the requested duration.")
    reply = ai.Propose.model_validate(dict(base_revision=state.revision, design=design))
    ai.handle_reply(state, prompt, reply)


def accept(state):
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def test_schema_and_discovery_match_filter_keys():
    schema = filters.AuraFilters.model_json_schema()["properties"]
    assert schema["aura_flags"]["properties"].keys() == filters.FLAGS.keys()
    assert schema["aura_flags"]["additionalProperties"] is False
    (entry,) = catalogue.discover("trigger", "aura flags")["matches"]
    assert entry["via"] == "aura_filters"
    assert len(entry["buff_only"]) == len(entry["debuff_only"]) == 5
    assert len(entry["either"]) == 6
    (entry,) = catalogue.discover("trigger", "dispel types")["matches"]
    assert set(entry["values"]) == {"Magic", "Curse", "Poison", "Disease", "Bleed", "Enrage"}


@pytest.mark.parametrize("key", filters.FLAGS)
@pytest.mark.parametrize("value", [True, False])
def test_each_flag_is_a_tristate_separate_from_own_casts(key, value):
    raw = {"debuffType": "HELPFUL" if key in filters.BUFF_ONLY else "HARMFUL"}
    chosen = filters.AuraFilters(aura_flags={key: value})
    filters.write(raw, chosen)
    where = raw["nativeFilters"] if key in filters.NATIVE else raw
    assert where[key] is value
    filters.set_caster(raw, True)
    assert filters.read(raw) == chosen
    filters.write(raw, None)
    assert filters.read(raw) is None and raw["nativeFilters"] == {"PLAYER": True}


@pytest.mark.parametrize(
    "display", [None, {"type": "bar"}, {"type": "text", "format": "remaining"}]
)
def test_combination_reimport_caster_and_clear_preserve_duration(display):
    state = Workspace.start(Start(mode="create"))
    propose(state, type="create", icons=[timed(display=display)])
    review = " ".join(state.pending.changes)
    assert "Magic" in review and "exclude Disease" in review and "exclude boss aura" in review
    state = Workspace.model_validate_json(state.model_dump_json())
    row = accept(state)["d"]
    raw = trigger_of(row)
    assert raw["includeDispelTypes"] == {"Magic": True, "Poison": True}
    assert raw["excludeDispelTypes"] == {"Disease": True} and raw["isBossAura"] is False
    assert raw["nativeFilters"] == {"CROWD_CONTROL": True, "RAID_IN_COMBAT": False}
    assert raw["secretTotal"] == "27" and not raw["secretUseSpellIDs"]
    state = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    settings = json.loads(ai.context(state, "What does this filter?"))["icon"]
    assert settings["aura_filters"] == PROPERTIES and settings["caster"] == "any"
    propose(state, type="edit", target="root", caster="mine")
    after = trigger_of(accept(state)["d"])
    assert after == {**raw, "nativeFilters": {**raw["nativeFilters"], "PLAYER": True}}
    propose(state, type="edit", target="root", aura_filters="clear")
    assert "Cleared" in " ".join(state.pending.changes)
    cleared = trigger_of(accept(state)["d"])
    assert cleared["nativeFilters"] == {"PLAYER": True} and cleared["secretTotal"] == "27"
    assert filters.read(cleared) is None
    state.navigate(Navigate(base_revision=2, direction="undo"))
    assert trigger_of(decode(state.export_paste())["d"]) == after


def test_append_exact_then_switch_to_duration_and_replace_filters():
    state = Workspace.start(Start(mode="create", recipe="druid"))
    propose(
        state,
        type="extend",
        icons=[
            dict(
                type="aura",
                spell="id/25771",
                unit="target",
                aura_type="debuff",
                caster="mine",
                aura_filters=PROPERTIES,
            )
        ],
    )
    before = accept(state)
    old = trigger_of(before["c"][2])
    assert old["auraspellids"] == {1: "25771"} and filters.read(old)
    propose(state, type="edit", target="node_3", match_by_duration=TOTAL, caster="any")
    middle = accept(state)
    modified = trigger_of(middle["c"][2])
    assert filters.read(old) == filters.read(modified)
    assert "PLAYER" not in modified["nativeFilters"] and not modified["auraspellids"]
    propose(
        state,
        type="edit",
        target="node_3",
        aura_filters={"include_dispel_types": ["Bleed", "Enrage"]},
    )
    doc = accept(state)
    assert doc["c"][1] == before["c"][1]
    new = trigger_of(doc["c"][2])
    assert new["includeDispelTypes"] == {"Bleed": True, "": True}
    assert not {"excludeDispelTypes", "nativeFilters", "isBossAura"}.intersection(new)
    assert new["secretTotal"] == "27"


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"include_dispel_types": ["none"]},
        {"include_dispel_types": [""]},
        {"include_dispel_types": ["Magic", "Magic"]},
        {"include_dispel_types": ["Poison"], "exclude_dispel_types": ["Poison"]},
        {"aura_flags": {"PLAYER": True}},
        {"aura_flags": {"nameplateShowAll": True}},
        {"aura_flags": {"isBossAura": 1}},
        {"aura_flags": {"RAID": "false"}},
        {"aura_flags": {"isBossOrRoleAura": False, "isRoleAura": True}},
    ],
)
def test_reject_unknown_unsafe_or_conflicting_inputs(bad):
    with pytest.raises(ValidationError):
        filters.AuraFilters.model_validate(bad)


def test_wrong_polarity_cooldown_or_unapproved_edit_rejected():
    state = Workspace.start(Start(mode="create"))
    with pytest.raises(AuraError):
        propose(state, type="create", icons=[timed(aura_type="buff")])
    assert state.empty and not state.pending
    propose(state, type="create", icons=[timed()])
    row = accept(state)["d"]

    def changed(**values):
        return {
            **row,
            "triggers": {
                **row["triggers"],
                1: {**row["triggers"][1], "trigger": {**trigger_of(row), **values}},
            },
        }

    for bad in (
        dict(includeDispelTypes={"Enrage": True}),
        dict(isStealable=True),
        dict(isBossAura=0),
        dict(nativeFilters={"Unknown": False}),
    ):
        with pytest.raises(AuraError):
            trigger_kind(changed(**bad))
    with pytest.raises(AuraError):
        check_icon_edit(row, changed(isBossAura=True), (Caster(op="set_caster", caster="any"),))
    item = Workspace.start(Start(mode="create"))
    propose(
        item,
        type="create",
        icons=[dict(type="cooldown", source=dict(type="equipment_slot", slot=13), show="always")],
    )
    accept(item)
    with pytest.raises(AuraError):
        propose(item, type="edit", target="root", aura_filters=PROPERTIES)


def test_lookup_and_existing_spell_can_suggest_combination(monkeypatch):
    db = gamedata.current()
    hit = gamedata.Hit(
        "spell", "Example", 25771, True, 27000, "unmarked", "Curse", {"isBossAura": True}
    )
    monkeypatch.setitem(db.spells.ids, hit.id, hit)
    state = Workspace.start(Start(mode="create"))
    ctx = SimpleNamespace(deps=ai.TurnScope(ai.context(state, "Find a debuff")), run_step=1)
    result = ai.search_game(ctx, [ai.SpellQuery(use="aura", query="25771")])
    offer = result["matches"][0]["player_debuff_alternative"]
    assert offer == {
        "type": "duration_aura",
        "match_by_duration": TOTAL,
        "aura_filters": {"include_dispel_types": ["Curse"], "aura_flags": {"isBossAura": True}},
    }
    propose(
        state,
        type="create",
        icons=[
            dict(type="aura", spell="id/25771", unit="player", aura_type="debuff", caster="any")
        ],
    )
    accept(state)
    alternative = json.loads(ai.context(state, "How else can I track it?"))["capabilities"][
        "duration_alternative"
    ]
    assert alternative["aura_filters"] == offer["aura_filters"]
    propose(
        state,
        type="edit",
        target="root",
        match_by_duration=TOTAL,
        aura_filters=alternative["aura_filters"],
    )
    assert trigger_of(accept(state)["d"])["isBossAura"] is True


def test_live_discover_dispel_and_duration_from_name(pytestconfig):
    if not pytestconfig.getoption("--m1-live"):
        pytest.skip("Opt in with --m1-live")
    state = Workspace.start(Start(mode="create"))
    agent = ai.configured()
    assert agent
    prompt = ai.context(
        state,
        "Show Toxic Contagion on me, any caster. Use the game data to suggest my filter options.",
    )
    result = asyncio.run(agent.respond(prompt))
    assert isinstance(result.reply, ai.Ask), result.reply
    ai.handle_reply(state, prompt, result.reply, result.hits)
    assert not state.pending and state.empty
    assert any(hit.id == 6672 and hit.dispel_type == "Disease" for hit in result.hits)
    alternative = next(
        (c for c in result.reply.choices if c.design.icons[0].type == "duration_aura"), None
    )
    assert alternative, result.reply
    state.propose(next(c.proposal for c in state.choices if c.label == alternative.label))
    raw = trigger_of(accept(state)["d"])
    assert raw["includeDispelTypes"] == {"Disease": True}
    assert raw["secretTotal"] == "60" and not raw["secretUseSpellIDs"]


def test_live_combined_properties(pytestconfig):
    if not pytestconfig.getoption("--m1-live"):
        pytest.skip("Opt in with --m1-live")
    state = Workspace.start(Start(mode="create"))
    agent = ai.configured()
    assert agent
    prompt = ai.context(
        state,
        "Show an icon for any Magic or Poison debuff on me from any caster that lasts exactly 27 seconds, is crowd control, and is not a boss aura.",
    )
    result = asyncio.run(agent.respond(prompt))
    ai.handle_reply(state, prompt, result.reply, result.hits)
    assert state.pending, result.reply
    raw = trigger_of(accept(state)["d"])
    assert raw["secretTotal"] == "27" and raw["secretTotalOperator"] == "="
    assert raw["nativeFilters"] == {"CROWD_CONTROL": True} and raw["isBossAura"] is False
    assert raw["includeDispelTypes"] == {"Magic": True, "Poison": True}
