"""Only native AND combinations with the cooldown as the primary trigger."""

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
    SetProperties,
    TrackCooldown,
    check_icon_edit,
    trigger_of,
)
from aura_goblin.history import History
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

POTION = Item(type="item", item_id=13446)
SLOT = EquipmentSlot(type="equipment_slot", slot=13)
COUNT = ItemCount(type="item_count", item_id=13446, minimum=2)
EQUIPPED = ItemEquipped(type="item_equipped", item_id=20130, slot=13)
BOTH = Activation(mode="all", filters=[COUNT, EQUIPPED])


def apply(state, *ops):
    state.propose(Proposal(base_revision=state.revision, operations=ops))
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


@pytest.mark.parametrize(
    "params",
    [
        {"spell": "paladin/Judgement"},
        {"source": POTION},
        {"source": SLOT},
    ],
)
def test_native_filters_follow_primary_and_survive_reimport_and_edits(params):
    state = Workspace.start(Start(mode="create"))
    operation = TrackCooldown(op="track_cooldown", show="always", activation=BOTH, **params)
    state.propose(Proposal(base_revision=0, operations=(operation,)))
    assert state.empty
    (line,) = state.pending.changes
    assert "Major Healing Potion" in line and "at least 2" in line
    assert "Diamond Flask" in line and "Upper trinket" in line
    assert "always shown" not in line and "ready" not in line
    state = Workspace.model_validate_json(state.model_dump_json())
    state.decide(Decision(base_revision=0, proposal_id=state.pending.id, accept=True))
    original = state.export_paste()
    row = decode(original)["d"]
    triggers = row["triggers"]
    assert triggers["disjunctive"] == "all" and triggers["activeTriggerMode"] == 1
    assert trigger_of(row)["genericShowOn"] == "showAlways"
    assert triggers[2] == {
        "trigger": {
            "type": "item",
            "event": "Item Count",
            "itemName": 13446,
            "use_itemName": True,
            "use_exact_itemName": True,
            "use_count": True,
            "count": 2,
            "count_operator": ">=",
        },
        "untrigger": {},
    }
    assert triggers[3] == {
        "trigger": {
            "type": "item",
            "event": "Item Equipped",
            "itemName": 20130,
            "use_itemName": True,
            "use_itemSlot": True,
            "itemSlot": 13,
        },
        "untrigger": {},
    }
    edit = Workspace.start(Start(mode="edit", paste=original))
    assert edit.summary().activation == BOTH
    assert edit.summary().show == "always"
    assert edit.summary().visibility == "Whenever item filters match"
    updated = apply(
        edit,
        CooldownShow(op="set_cooldown_show", show="cooldown"),
        SetProperties(op="set_properties", properties={"zoom": 0.1}),
    )["d"]
    assert updated["uid"] == row["uid"]
    for i in (2, 3):
        assert equal(updated["triggers"][i], triggers[i])
    assert trigger_of(updated)["genericShowOn"] == "showOnCooldown"
    edit.navigate(Navigate(base_revision=1, direction="undo"))
    assert edit.export_paste() == original


def test_filter_replacement_and_removal_are_explicit_and_scoped_to_one_hud_member():
    state = Workspace.start(Start(mode="create"))
    group = apply(
        state,
        TrackCooldown(op="track_cooldown", source=POTION, show="always"),
        AddAura(op="add_aura", kind="cooldown", source=SLOT, activation=BOTH),
    )
    first, second = group["c"][1], group["c"][2]
    assert 2 not in first["triggers"] and "disjunctive" not in first["triggers"]
    assert state.summary("node_3").activation == BOTH
    anywhere = Activation(filters=[ItemEquipped(type="item_equipped", item_id=20130)])
    updated = apply(
        state, SetActivation(op="set_activation", target="node_3", activation=anywhere)
    )["c"]
    assert equal(updated[1], first) and equal(trigger_of(updated[2]), trigger_of(second))
    assert any("Removed" in line and "Upper trinket" in line for line in state.latest)
    assert any("Show only if" in line and "Diamond Flask" in line for line in state.latest)
    trigger = updated[2]["triggers"][2]["trigger"]
    assert "itemSlot" not in trigger and "use_itemSlot" not in trigger
    removed = apply(state, SetActivation(op="set_activation", target="node_3", activation=None))
    assert state.summary("node_3").activation is None
    assert equal(removed["c"][2]["triggers"], {1: second["triggers"][1], "activeTriggerMode": -10})
    state.navigate(Navigate(direction="undo", base_revision=3))
    assert state.summary("node_3").activation == anywhere


@pytest.mark.parametrize(
    "data",
    [
        {"mode": "any", "filters": [COUNT]},
        {"mode": "custom", "filters": [COUNT]},
        {"filters": []},
        {"filters": [COUNT, EQUIPPED, COUNT]},
        {"filters": [COUNT, COUNT]},
        {"filters": [COUNT, COUNT.model_copy(update={"minimum": 3})]},
        {"filters": [EQUIPPED, EQUIPPED.model_copy(update={"item_id": 19950})]},
        {"filters": [{"type": "item_count", "item_id": True, "minimum": 1}]},
        {"filters": [{"type": "item_count", "item_id": 13446, "minimum": 0}]},
        {"filters": [{"type": "item_count", "item_id": 13446, "minimum": "2"}]},
        {"filters": [{"type": "item_equipped", "item_id": 20130, "slot": 4}]},
        {"filters": [{"type": "custom", "code": "ignored"}]},
    ],
)
def test_invalid_combinations_are_rejected(data):
    with pytest.raises(ValidationError):
        Activation.model_validate(data)


def test_filters_never_imply_readiness_or_apply_to_modern_auras():
    with pytest.raises(ValidationError):
        AddAura(op="add_aura", spell="druid/Rejuvenation", activation=BOTH)
    state = Workspace.start(Start(mode="create", recipe="druid"))
    with pytest.raises(AuraError):
        apply(state, SetActivation(op="set_activation", activation=BOTH))
    assert not state.pending
    for source in (POTION, SLOT):
        with pytest.raises(AuraError):
            cooldowns.item_icon(source, "ready", BOTH)
        imported = Workspace.start(
            Start(mode="edit", paste=cooldowns.item_icon(source, "always", BOTH))
        )
        with pytest.raises(AuraError):
            apply(imported, CooldownShow(op="set_cooldown_show", show="ready"))
        assert not imported.pending


def test_unapproved_trigger_changes_and_imports_are_blocked():
    data = decode(cooldowns.item_icon(POTION, activation=BOTH))
    row = data["d"]
    triggers = row["triggers"]
    altered = [
        {"activeTriggerMode": 2},
        {"disjunctive": "any"},
        {"customTriggerLogic": "ignored"},
        {4: {"trigger": {"event": "Item Equipped"}, "untrigger": {}}},
    ]
    for index, fields in (
        (2, {"count_operator": "<"}),
        (2, {"use_exact_itemName": False}),
        (2, {"use_includeBank": True}),
        (2, {"use_count": False}),
        (3, {"itemSlot": 4}),
        (3, {"use_itemSlot": False}),
        (3, {"use_inverse": True}),
    ):
        altered.append(
            {index: {"trigger": {**triggers[index]["trigger"], **fields}, "untrigger": {}}}
        )
    for patch in altered:
        changed = {**row, "triggers": {**triggers, **patch}}
        with pytest.raises(AuraError):
            History.start(encode({**data, "d": changed}))
    switched = decode(cooldowns.item_icon(SLOT, activation=BOTH))["d"]
    with pytest.raises(AuraError):
        check_icon_edit(row, switched, (SetActivation(op="set_activation", activation=BOTH),))
