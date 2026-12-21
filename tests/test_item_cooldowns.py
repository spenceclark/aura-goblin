"""Distinct cooldown sources, from a blank review to an imported mixed HUD."""

import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from aura_goblin import catalogue
from aura_goblin.codec import decode, encode
from aura_goblin.cooldowns import (
    ITEM_LIMITS,
    EquipmentSlot,
    Item,
    item_icon,
    item_source,
)
from aura_goblin.editing import (
    AddAura,
    CooldownShow,
    MakeCopy,
    Proposal,
    SetProperties,
    TrackCooldown,
    trigger_of,
)
from aura_goblin.history import History
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

FIXED = Item(type="item", item_id=20130)
POTION = Item(type="item", item_id=13446)
UPPER = EquipmentSlot(type="equipment_slot", slot=13)


def test_item_example_reopens_with_distinct_sources_and_native_settings():
    paste = (Path(__file__).parents[1] / "examples/m2-items.txt").read_text().strip()
    state = Workspace.start(Start(mode="edit", paste=paste))
    assert [v.summary.source for v in state.node_views()[1:]] == [
        FIXED,
        UPPER,
        POTION,
        Item(type="item", item_id=13444),
        Item(type="item", item_id=14530),
    ]
    members = decode(state.export_paste())["c"]
    assert members[2]["zoom"] == 0.2 and members[2]["cooldownEdge"] is True
    for i, member in enumerate(members.values()):
        assert trigger_of(member)["genericShowOn"] == "showAlways"
        assert (member["xOffset"], member["yOffset"]) == (i * 56, 0)


def review(state, *ops):
    state.propose(Proposal(base_revision=state.revision, operations=ops))
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def test_trinket_item_and_slot_in_one_mixed_hud():
    state = Workspace.start(Start(mode="create"))
    operations = (
        TrackCooldown(op="track_cooldown", source=FIXED, show="always"),
        AddAura(
            op="add_aura",
            kind="cooldown",
            source=UPPER,
            settings=(SetProperties(op="set_properties", properties={"cooldownEdge": True}),),
        ),
        AddAura(op="add_aura", kind="cooldown", spell="paladin/Judgement", show="ready"),
    )
    state.propose(Proposal(base_revision=0, operations=operations))
    assert state.empty
    _, fixed, slot, spell = state.pending.changes
    assert "Diamond Flask (item 20130)" in fixed and "slot 13" in slot and "Judgement" in spell
    assert ITEM_LIMITS in fixed and ITEM_LIMITS in slot and ITEM_LIMITS not in spell
    state = Workspace.model_validate_json(state.model_dump_json())
    state.decide(Decision(base_revision=0, proposal_id=state.pending.id, accept=True))
    original = state.export_paste()
    old = decode(original)
    fixed, slot, spell = old["c"].values()
    assert not fixed["load"] and not slot["load"] and spell["load"]["use_class_and_spec"] is True
    assert trigger_of(fixed) == {
        "type": "item",
        "event": "Cooldown Progress (Item)",
        "itemName": 20130,
        "use_itemName": True,
        "genericShowOn": "showAlways",
        "use_genericShowOn": True,
    }
    assert trigger_of(slot) == {
        "type": "item",
        "event": "Cooldown Progress (Equipment Slot)",
        "itemSlot": 13,
        "use_itemSlot": True,
        "genericShowOn": "showAlways",
        "use_genericShowOn": True,
    }
    assert slot["cooldownEdge"] is True
    assert trigger_of(spell)["type"] == "spell"

    edit = Workspace.start(Start(mode="edit", paste=original))
    assert [v.summary.source for v in edit.node_views()[1:]] == [FIXED, UPPER, None]
    changed = review(
        edit,
        CooldownShow(op="set_cooldown_show", show="cooldown", target="node_3"),
        SetProperties(op="set_properties", target="node_3", properties={"zoom": 0.2}),
    )
    updated = changed["c"][2]
    assert item_source(updated) == UPPER and updated["uid"] == slot["uid"]
    assert updated["zoom"] == 0.2 and updated["cooldownEdge"] is True
    assert trigger_of(updated)["genericShowOn"] == "showOnCooldown"
    assert equal(old["d"], changed["d"])
    assert equal(fixed, changed["c"][1]) and equal(spell, changed["c"][3])
    edit.navigate(Navigate(base_revision=1, direction="undo"))
    assert edit.export_paste() == original
    edit.navigate(Navigate(base_revision=2, direction="redo"))
    assert equal(decode(edit.export_paste()), changed)
    copied = review(edit, MakeCopy(op="make_copy"))
    assert copied["c"][2]["uid"] != slot["uid"]
    assert item_source(copied["c"][2]) == UPPER


def test_same_number_is_a_different_source_and_old_spell_proposals_still_load():
    state = Workspace.start(Start(mode="create"))
    legacy = Proposal.model_validate_json(
        '{"base_revision":0,"operations":[{"op":"track_cooldown","spell":"id/13","show":"always"}]}'
    )
    review(state, *legacy.operations)
    assert state.summary().source is None
    for source in (Item(type="item", item_id=13), UPPER):
        current = review(state, TrackCooldown(op="track_cooldown", source=source, show="always"))
        assert item_source(current["d"]) == source
        assert ITEM_LIMITS in state.latest
    assert "Upper trinket" in state.description()


def test_full_hud_with_native_settings_retains_every_target_and_the_selected_icon():
    from aura_goblin.editing import MAX_MEMBERS
    from aura_goblin.inference import MAX_CONTEXT, context

    state = Workspace.start(Start(mode="create"))
    native = SetProperties(op="set_properties", properties={"zoom": 0.2, "cooldownEdge": True})
    member = AddAura(op="add_aura", kind="cooldown", source=UPPER, settings=(native,))
    review(
        state,
        TrackCooldown(op="track_cooldown", source=FIXED, show="always"),
        *([member] * (MAX_MEMBERS - 2)),
    )
    state.select(f"node_{MAX_MEMBERS}")
    prompt = context(state, "Make the first icon 60 pixels.")
    assert len(prompt.encode()) <= MAX_CONTEXT
    data = json.loads(prompt)
    assert [entry["id"] for entry in data["group"]] == [
        f"node_{i}" for i in range(1, MAX_MEMBERS + 1)
    ]
    assert data["group"][1]["source"] == FIXED.model_dump()
    assert data["group"][-1]["source"] == UPPER.model_dump()
    assert data["selected_node"] == data["group"][-1]["id"]
    assert data["icon"]["native"]["zoom"] == 0.2
    assert "extend" not in data["capabilities"]["designs"]


@pytest.mark.parametrize("source", [FIXED, POTION, UPPER])
def test_stock_and_usability_are_not_inferred_from_timer(source):
    state = Workspace.start(Start(mode="create"))
    with pytest.raises(AuraError):
        review(state, TrackCooldown(op="track_cooldown", source=source, show="ready"))
    assert state.empty and not state.pending
    review(state, TrackCooldown(op="track_cooldown", source=source, show="cooldown"))
    paste = state.export_paste()
    assert state.summary().source == source and ITEM_LIMITS in state.description()
    with pytest.raises(AuraError):
        review(state, CooldownShow(op="set_cooldown_show", show="ready"))
    assert not state.pending and state.export_paste() == paste


def test_slot_ids_are_drawn_from_the_pinned_forever_enum():
    for slot in catalogue.equipment_slots():
        source = EquipmentSlot(type="equipment_slot", slot=slot)
        result = Workspace.start(Start(mode="edit", paste=item_icon(source)))
        assert result.summary().source == source
        assert catalogue.slot_label(slot) in result.description()
    for slot in (True, "13", 0, 4, 20, 28):
        with pytest.raises(ValidationError):
            EquipmentSlot(type="equipment_slot", slot=slot)


def test_sources_are_exclusive_and_positive_ids_are_strict():
    for value in (True, 0, -1, "20130", 13.0, 2**31):
        with pytest.raises(ValidationError):
            Item(type="item", item_id=value)
    with pytest.raises(ValidationError):
        TrackCooldown(op="track_cooldown", spell="id/20130", source=FIXED, show="always")
    with pytest.raises(ValidationError):
        TrackCooldown(op="track_cooldown", show="always")
    with pytest.raises(ValidationError):
        AddAura(op="add_aura", kind="aura", source=UPPER)


@pytest.mark.parametrize(
    ("source", "override"),
    [
        (FIXED, {"itemName": "20130"}),
        (FIXED, {"itemSlot": 13}),
        (FIXED, {"spellName": 20130}),
        (FIXED, {"genericShowOn": "showOnReady"}),
        (UPPER, {"itemSlot": 4}),
        (UPPER, {"use_showgcd": True}),
        (UPPER, {"event": "Cooldown Progress (Item)"}),
    ],
)
def test_imported_trigger_fields_cannot_change_the_source_contract(source, override):
    data = decode(item_icon(source))
    row = data["d"]
    triggers = row["triggers"]
    entry = {**triggers[1], "trigger": {**trigger_of(row), **override}}
    tampered = {**row, "triggers": {**triggers, 1: entry}}
    with pytest.raises(AuraError):
        History.start(encode({**data, "d": tampered}))
