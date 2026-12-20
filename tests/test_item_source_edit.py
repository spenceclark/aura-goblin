"""Retarget an item timer in place, leaving explicit filters and identity intact."""

import pytest
from pydantic import ValidationError

from aura_goblin import cooldowns
from aura_goblin.candidate import rejuvenation
from aura_goblin.codec import decode, encode
from aura_goblin.cooldowns import Activation, EquipmentSlot, Item, ItemCount, ItemEquipped
from aura_goblin.editing import (
    AddAura,
    CooldownShow,
    Proposal,
    SetActivation,
    SetInventoryCount,
    SetItemSource,
    SetLoad,
    SetProperties,
    TrackCooldown,
    check_icon_edit,
    trigger_of,
)
from aura_goblin.regions import Bar, Text
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

HEAL = Item(type="item", item_id=13446)
MANA = Item(type="item", item_id=13444)
BANDAGE = Item(type="item", item_id=14530)
UPPER = EquipmentSlot(type="equipment_slot", slot=13)
LOWER = EquipmentSlot(type="equipment_slot", slot=14)
FILTERS = Activation(
    filters=[
        ItemEquipped(type="item_equipped", item_id=20130, slot=13),
        ItemCount(type="item_count", item_id=HEAL.item_id, minimum=2),
    ]
)


def change(source, target="root"):
    return SetItemSource(op="set_item_source", source=source, target=target)


def apply(state, *ops):
    state.propose(Proposal(base_revision=state.revision, operations=ops))
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def defaults(paste):
    data = decode(paste)
    row = data["d"]
    entries = dict(row["triggers"])
    for i in (1, 2, 3, 4):
        if i in entries:
            entry = entries[i]
            entries[i] = {**entry, "trigger": {**entry["trigger"], "names": {}, "spellIds": {}}}
    parts = dict(row["subRegions"])
    if 2 in parts:
        token = parts[2]["text_text"]
        parts[2] = {**parts[2], "text_alpha": 1, f"text_text_format_{token[1:]}_format": "none"}
    updated = {
        **row,
        "id": "An imported character's display",
        "triggers": entries,
        "subRegions": parts,
        "width": 49,
        "height": 60,
        "xOffset": 135,
        "load": {"use_never": True, "use_combat": False, "spec": {"multi": {}}},
        "cooldownEdge": True,
        "zoom": 0.17,
        "config": {},
    }
    return encode({**data, "d": updated})


@pytest.mark.parametrize(
    "source, replacement",
    [
        (HEAL, MANA),
        (UPPER, LOWER),
        (HEAL, UPPER),
        (UPPER, MANA),
        (UPPER, Item(type="item", item_id=13)),
    ],
)
def test_retarget_preserves_imported_fields_identity_and_independent_bindings(source, replacement):
    paste = defaults(cooldowns.item_icon(source, "cooldown", FILTERS, BANDAGE.item_id))
    state = Workspace.start(Start(mode="edit", paste=paste))
    row = decode(paste)["d"]
    state.propose(Proposal(base_revision=0, operations=(change(replacement),)))
    assert state.export_paste() == paste
    review = " ".join(state.pending.changes)
    assert cooldowns.item_label(source) in review and cooldowns.item_label(replacement) in review
    assert "Heavy Runecloth Bandage" in review and "Diamond Flask" in review
    assert "display name stays unchanged" in review and row["id"] not in review
    assert cooldowns.ITEM_LIMITS in review
    state = Workspace.model_validate_json(state.model_dump_json())
    state.decide(Decision(base_revision=0, proposal_id=state.pending.id, accept=True))
    updated = decode(state.export_paste())["d"]
    primary = trigger_of(decode(cooldowns.item_icon(replacement, "cooldown"))["d"])
    expected = {**row["triggers"][1], "trigger": {**primary, "names": {}, "spellIds": {}}}
    assert equal(updated, {**row, "triggers": {**row["triggers"], 1: expected}})
    assert state.summary().source == replacement
    assert state.summary().spell == cooldowns.item_label(replacement)
    assert (
        state.summary().inventory_count == BANDAGE.item_id and state.summary().activation == FILTERS
    )
    state.navigate(Navigate(base_revision=1, direction="undo"))
    assert state.export_paste() == paste
    state.navigate(Navigate(base_revision=2, direction="redo"))
    assert equal(decode(state.export_paste())["d"], updated)
    reopened = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    assert equal(apply(reopened, change(source))["d"], row)


def test_linked_count_follows_fixed_source_and_keeps_its_own_native_defaults():
    paste = defaults(cooldowns.item_icon(HEAL, inventory_count=HEAL.item_id))
    state = Workspace.start(Start(mode="edit", paste=paste))
    row = decode(paste)["d"]
    new = apply(state, change(MANA))["d"]
    assert state.summary().inventory_count == MANA.item_id
    assert cooldowns.describe_count(MANA.item_id) in state.latest
    assert equal(new["subRegions"], row["subRegions"])
    for i in (1, 2):
        trigger = row["triggers"][i]["trigger"]
        assert equal(new["triggers"][i]["trigger"], {**trigger, "itemName": MANA.item_id})
    changed = apply(state, change(LOWER))["d"]
    assert equal(changed["triggers"][2], new["triggers"][2])
    assert state.summary().inventory_count == MANA.item_id
    assert "inventory count still tracks Major Mana Potion" in " ".join(state.latest)
    apply(state, change(HEAL))
    assert state.summary().inventory_count == MANA.item_id


def test_rebind_shared_count_without_changing_its_activation_requirement():
    paste = defaults(cooldowns.item_icon(HEAL, "always", FILTERS, HEAL.item_id))
    state = Workspace.start(Start(mode="edit", paste=paste))
    row = decode(paste)["d"]
    assert row["subRegions"][2]["text_text"] == "%3.stacks"
    new = apply(state, change(MANA))["d"]
    assert equal(new["triggers"][3], row["triggers"][3])
    assert new["triggers"][4]["trigger"]["itemName"] == MANA.item_id
    assert "count" not in new["triggers"][4]["trigger"]
    assert state.summary().activation == FILTERS and state.summary().inventory_count == MANA.item_id
    text = new["subRegions"][2]
    assert text["text_text"] == "%4.stacks" and text["text_text_format_4.stacks_format"] == "none"
    assert "text_text_format_3.stacks_format" not in text
    assert equal(apply(state, change(HEAL))["d"], row)


@pytest.mark.parametrize("override", [None, HEAL.item_id, BANDAGE.item_id])
@pytest.mark.parametrize("reverse", [False, True])
def test_explicit_count_and_filter_override_in_either_order(override, reverse):
    paste = cooldowns.item_icon(HEAL, "always", FILTERS, HEAL.item_id)
    state = Workspace.start(Start(mode="edit", paste=paste))
    operations = [
        change(MANA),
        SetActivation(op="set_activation", activation=None),
        SetInventoryCount(op="set_inventory_count", inventory_count=override),
        CooldownShow(op="set_cooldown_show", show="cooldown"),
        SetLoad(op="set_load", load={"mounted": False}),
        SetProperties(op="set_properties", properties={"zoom": 0.2}),
    ]
    new = apply(state, *(operations[::-1] if reverse else operations))["d"]
    assert state.summary().activation is None and state.summary().inventory_count == override
    assert state.summary().source == MANA and state.summary().show == "cooldown"
    assert new["zoom"] == 0.2 and new["load"] == {"use_mounted": False}
    assert state.revision == 1


@pytest.mark.parametrize(
    "display", [None, Bar(type="bar", progress="elapsed"), Text(type="text", format="name")]
)
def test_only_selected_group_display_changes_without_renames(display):
    draft = Workspace.start(Start(mode="create"))
    data = apply(
        draft,
        TrackCooldown(op="track_cooldown", source=MANA, show="always"),
        AddAura(op="add_aura", kind="cooldown", source=HEAL, display=display, activation=FILTERS),
    )
    state = Workspace.start(Start(mode="edit", paste=draft.export_paste()))
    updated = apply(state, change(MANA, "node_3"))
    assert equal(updated["d"], data["d"]) and equal(updated["c"][1], data["c"][1])
    row, new = data["c"][2], updated["c"][2]
    primary = {**row["triggers"][1], "trigger": {**trigger_of(row), "itemName": MANA.item_id}}
    assert equal(new, {**row, "triggers": {**row["triggers"], 1: primary}})
    assert state.summary("node_3").source == MANA
    assert all(line.startswith("Display 3:") for line in state.latest)
    assert "Major Mana Potion" in state.latest[0] and "Major Healing Potion" in state.latest[0]


@pytest.mark.parametrize(
    "paste", [rejuvenation(), cooldowns.cooldown_icon("Judgement", "PALADIN", (20271,))]
)
def test_only_existing_item_timers_can_be_retargeted(paste):
    state = Workspace.start(Start(mode="edit", paste=paste))
    with pytest.raises(AuraError):
        state.propose(Proposal(base_revision=0, operations=(change(UPPER),)))
    assert not state.pending and state.export_paste() == paste


def test_no_operation_for_same_source_or_unsupported_combinations():
    paste = cooldowns.item_icon(UPPER)
    state = Workspace.start(Start(mode="edit", paste=paste))
    state.propose(Proposal(base_revision=0, operations=(change(UPPER),)))
    assert not state.pending
    for op in (change(HEAL), CooldownShow(op="set_cooldown_show", show="ready")):
        with pytest.raises(AuraError):
            state.propose(Proposal(base_revision=0, operations=(op, change(MANA))))
    for source in (
        {"type": "item", "item_id": True},
        {"type": "equipment_slot", "slot": 4},
        {"type": "spell", "spell": "id/13"},
    ):
        with pytest.raises(ValidationError):
            change(source)
    assert not state.pending and state.export_paste() == paste


def test_verifier_rejects_extra_changes_even_when_recognisable():
    paste = defaults(cooldowns.item_icon(HEAL, inventory_count=HEAL.item_id))
    state = Workspace.start(Start(mode="edit", paste=paste))
    old = decode(paste)["d"]
    new = apply(state, change(MANA))["d"]
    entries = new["triggers"]
    primary = entries[1]
    for altered in (
        {**new, "id": "Not approved"},
        {**new, "triggers": {**entries, 2: old["triggers"][2]}},
        {
            **new,
            "triggers": {
                **entries,
                1: {**primary, "trigger": {**primary["trigger"], "itemName": 893456}},
            },
        },
        {
            **new,
            "triggers": {
                **entries,
                1: {
                    **primary,
                    "trigger": {k: v for k, v in primary["trigger"].items() if k != "names"},
                },
            },
        },
    ):
        with pytest.raises(AuraError):
            check_icon_edit(old, altered, (change(MANA),))
