"""The display count is independent from cooldown and optional minimum stock."""

import pytest
from pydantic import ValidationError

from aura_goblin import cooldowns
from aura_goblin.codec import decode, encode
from aura_goblin.cooldowns import Activation, EquipmentSlot, Item, ItemCount, ItemEquipped
from aura_goblin.editing import (
    AddAura,
    CooldownShow,
    Proposal,
    SetActivation,
    SetInventoryCount,
    SetProperties,
    TrackCooldown,
    check_icon_edit,
    trigger_of,
)
from aura_goblin.history import History
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

HEALING = 13446
MANA = 13444
POTION = Item(type="item", item_id=HEALING)
SLOT = EquipmentSlot(type="equipment_slot", slot=13)
MINIMUM = ItemCount(type="item_count", item_id=HEALING, minimum=2)
GEAR = ItemEquipped(type="item_equipped", item_id=20130, slot=13)
FILTERS = Activation(filters=[GEAR, MINIMUM])


def change(number, target="root"):
    return SetInventoryCount(op="set_inventory_count", inventory_count=number, target=target)


def filters(activation):
    return SetActivation(op="set_activation", activation=activation)


def apply(state, *ops):
    state.propose(Proposal(base_revision=state.revision, operations=ops))
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


@pytest.mark.parametrize("primary", [{"source": POTION}, {"source": SLOT}, {"spell": "id/13446"}])
def test_creation_review_and_reimport_keep_timer_and_exact_unfiltered_count(primary):
    state = Workspace.start(Start(mode="create"))
    track = TrackCooldown(op="track_cooldown", show="always", inventory_count=HEALING, **primary)
    row = apply(state, track)["d"]
    assert cooldowns.describe_count(HEALING) in state.latest[0]
    assert "Major Healing Potion" in state.latest[0]
    assert "ready" not in state.latest[0]
    assert row["triggers"]["activeTriggerMode"] == 1
    assert row["triggers"]["disjunctive"] == "all"
    assert row["triggers"][2]["trigger"] == {
        "event": "Item Count",
        "type": "item",
        "itemName": HEALING,
        "use_itemName": True,
        "use_exact_itemName": True,
    }
    text = row["subRegions"][2]
    assert text["text_visible"] and text["text_text"] == "%2.stacks"
    assert text["anchor_point"] == "BOTTOMRIGHT"
    paste = state.export_paste()
    edit = Workspace.start(Start(mode="edit", paste=paste))
    assert edit.summary().inventory_count == HEALING and edit.summary().activation is None
    edit.propose(Proposal(base_revision=0, operations=(change(HEALING),)))
    assert not edit.pending
    changed = apply(edit, change(MANA))["d"]
    assert equal(trigger_of(changed), trigger_of(row))
    assert changed["uid"] == row["uid"]
    assert changed["triggers"][2]["trigger"]["itemName"] == MANA
    assert cooldowns.describe_count(MANA) in edit.latest
    edit.navigate(Navigate(direction="undo", base_revision=1))
    assert edit.export_paste() == paste
    edit.navigate(Navigate(direction="redo", base_revision=2))
    removed = apply(edit, change(None))["d"]
    assert removed["subRegions"] == {1: {"type": "subbackground"}}
    assert equal(removed["triggers"], {1: row["triggers"][1], "activeTriggerMode": -10})
    assert edit.summary().inventory_count is None


def test_matching_minimum_is_reused_and_the_display_is_rebound_as_filters_change():
    original = cooldowns.item_icon(POTION, activation=FILTERS)
    state = Workspace.start(Start(mode="edit", paste=original))
    reused = apply(state, change(HEALING))["d"]
    assert equal(reused["triggers"], decode(original)["d"]["triggers"])
    assert reused["subRegions"][2]["text_text"] == "%3.stacks"
    assert reused["triggers"][3]["trigger"]["count"] == 2
    reordered = apply(state, filters(Activation(filters=[MINIMUM, GEAR])))["d"]
    assert reordered["subRegions"][2]["text_text"] == "%2.stacks"
    assert reordered["triggers"][2]["trigger"]["count"] == 2
    assert state.summary().inventory_count == HEALING
    no_minimum = apply(state, filters(None))["d"]
    assert no_minimum["subRegions"][2]["text_text"] == "%2.stacks"
    assert "count" not in no_minimum["triggers"][2]["trigger"]
    rebound = apply(state, filters(FILTERS))["d"]
    assert equal(rebound, reused)
    assert equal(apply(state, change(None))["d"], decode(original)["d"])


@pytest.mark.parametrize("reverse", [False, True])
def test_combined_clear_and_replacement_are_atomic_with_two_existing_filters(reverse):
    original = cooldowns.item_icon(SLOT, activation=FILTERS, inventory_count=MANA)
    state = Workspace.start(Start(mode="edit", paste=original))
    row = decode(original)["d"]
    assert row["subRegions"][2]["text_text"] == "%4.stacks"
    assert row["triggers"][4]["trigger"]["itemName"] == MANA
    ops = [filters(Activation(filters=[MINIMUM])), change(None)]
    new = apply(state, *(ops[::-1] if reverse else ops))["d"]
    assert equal(new["triggers"][2], row["triggers"][3])
    assert 3 not in new["triggers"] and 4 not in new["triggers"]
    assert 2 not in new["subRegions"]
    assert state.revision == 1
    state.navigate(Navigate(direction="undo", base_revision=1))
    assert state.export_paste() == original


def test_hud_edit_only_changes_the_selected_member():
    state = Workspace.start(Start(mode="create"))
    original = apply(
        state,
        TrackCooldown(op="track_cooldown", source=POTION, show="always", inventory_count=HEALING),
        AddAura(op="add_aura", source=SLOT, kind="cooldown", inventory_count=MANA),
    )
    updated = apply(state, change(None, target="node_3"))
    assert equal(updated["d"], original["d"])
    assert equal(updated["c"][1], original["c"][1])
    assert state.summary("node_2").inventory_count == HEALING
    assert state.summary("node_3").inventory_count is None


def test_rebinding_keeps_recognised_extra_fields_and_other_changes_preserve_count():
    data = decode(cooldowns.item_icon(POTION, inventory_count=HEALING))
    regions = data["d"]["subRegions"]
    defaults = {"text_alpha": 1, "rotateText": "NONE"}
    extra = {**regions, 2: {**regions[2], **defaults, "text_text_format_2.stacks_format": "none"}}
    entries = data["d"]["triggers"]
    stock = {**entries[2], "trigger": {**entries[2]["trigger"], "names": {}}}
    row = {**data["d"], "subRegions": extra, "triggers": {**entries, 2: stock}}
    paste = encode({**data, "d": row})
    state = Workspace.start(Start(mode="edit", paste=paste))
    moved = apply(state, filters(Activation(filters=[GEAR])))["d"]
    assert equal(moved["triggers"][3], stock)
    row = apply(state, filters(FILTERS))["d"]
    assert equal(
        row["subRegions"][2],
        {
            **regions[2],
            **defaults,
            "text_text": "%3.stacks",
            "text_text_format_3.stacks_format": "none",
        },
    )
    other = apply(
        state,
        CooldownShow(op="set_cooldown_show", show="cooldown"),
        SetProperties(op="set_properties", properties={"zoom": 0.2}),
    )["d"]
    assert equal(other["subRegions"], row["subRegions"])
    assert equal(other["triggers"][3], row["triggers"][3])


def test_unknown_count_bindings_or_unreviewed_edits_are_rejected():
    data = decode(cooldowns.item_icon(POTION, activation=FILTERS, inventory_count=MANA))
    row = data["d"]
    entries = row["triggers"]
    regions = row["subRegions"]
    for patch in (
        {"text_text": "%1.stacks"},
        {"text_text": "%2.stacks"},
        {"text_text": "%3.stacks"},
        {"text_text": "%5.stacks"},
        {"text_text": "%c"},
        {"text_visible": 1},
        {"text_fontSize": 81},
        {"text_font": "../custom.ttf"},
    ):
        changed = {**row, "subRegions": {**regions, 2: {**regions[2], **patch}}}
        with pytest.raises(AuraError):
            History.start(encode({**data, "d": changed}))
    for field in ("use_includeBank", "use_includeCharges", "use_count"):
        bad = {**entries[4], "trigger": {**entries[4]["trigger"], field: True}}
        with pytest.raises(AuraError):
            History.start(encode({**data, "d": {**row, "triggers": {**entries, 4: bad}}}))
    changed = decode(cooldowns.item_icon(POTION, activation=FILTERS, inventory_count=HEALING))["d"]
    with pytest.raises(AuraError):
        check_icon_edit(row, {**changed, "uid": row["uid"]}, (filters(FILTERS),))


def test_count_validation_requires_a_cooldown_and_positive_integer_item():
    for value in (True, "13446", 1.5, -1, 0, 2**31):
        with pytest.raises(ValidationError):
            change(value)
        with pytest.raises(AuraError):
            cooldowns.item_icon(POTION, inventory_count=value)
    with pytest.raises(ValidationError):
        AddAura(op="add_aura", spell="id/13446", inventory_count=HEALING)
    state = Workspace.start(Start(mode="create", recipe="druid"))
    with pytest.raises(AuraError):
        apply(state, change(HEALING))
    assert not state.pending and state.revision == 0
