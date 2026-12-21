"""Optional player-state load filters, separately from target and spell selection."""

from pathlib import Path

import pytest
from pydantic import ValidationError

from aura_goblin import catalogue, class_load
from aura_goblin.codec import decode, encode
from aura_goblin.cooldowns import Item, cooldown_icon, item_icon
from aura_goblin.editing import (
    AddAura,
    Proposal,
    SetLoad,
    TrackCooldown,
    TrackSpell,
    check_icon_edit,
    describe_load,
    load_filters,
)
from aura_goblin.history import History
from aura_goblin.recipes import RECIPES, group_preset
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

ITEM = Item(type="item", item_id=13446)
PLAYER = {"combat": True, "alive": True, "mounted": False}
FLAGS = {"use_combat": True, "use_alive": True, "use_mounted": False}


def load(target="root", **values):
    return SetLoad(op="set_load", target=target, load=values)


def apply(state, *ops):
    state.propose(Proposal(base_revision=state.revision, operations=ops))
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


@pytest.mark.parametrize(
    "paste",
    [
        RECIPES["druid"](),
        cooldown_icon("Judgement", "PALADIN", (20271,)),
        item_icon(ITEM, inventory_count=ITEM.item_id),
    ],
)
def test_partial_edits_preserve_other_filters_class_never_and_the_original(paste):
    data = decode(paste)
    icon = data["d"]
    original_load = {**icon["load"], "use_never": True, "spec": {"multi": {}}}
    original = {**icon, "load": original_load}
    imported = encode({**data, "d": original})
    state = Workspace.start(Start(mode="edit", paste=imported))
    assert state.summary().load == {} and state.summary().never_load
    state.propose(Proposal(base_revision=0, operations=(load(combat="clear"),)))
    assert not state.pending and state.export_paste() == imported
    changed = apply(state, load(**PLAYER))["d"]
    assert equal(changed, {**icon, "load": {**original_load, **FLAGS}})
    assert state.summary().load == PLAYER
    assert state.summary().never_load
    assert "Mounted changed from unrestricted to excluded." in state.latest
    assert describe_load(PLAYER) in state.description()
    second = apply(state, load(combat=False, mounted="clear"))["d"]
    assert equal(second["load"], {**original_load, "use_combat": False, "use_alive": True})
    assert "Mounted changed from excluded to unrestricted." in state.latest
    assert "use_mounted" not in second["load"]
    assert load_filters(second) == {"alive": True, "combat": False}
    assert equal(apply(state, load(combat="clear", alive="clear"))["d"], original)
    state.navigate(Navigate(base_revision=3, direction="undo"))
    assert equal(decode(state.export_paste())["d"], second)
    assert state.original_paste == imported or state.versions[0] == imported


def test_create_then_switch_sources_retains_flags_but_uses_the_new_class():
    state = Workspace.start(Start(mode="create"))
    settings = load(**PLAYER)
    proposal = Proposal(
        base_revision=0,
        operations=(
            TrackSpell(op="track_spell", spell="druid/Rejuvenation", unit="player", caster="mine"),
            settings,
        ),
    )
    state.propose(proposal)
    assert state.empty and describe_load(PLAYER) in state.pending.changes[0]
    with pytest.raises(TypeError):
        settings.load["combat"] = False
    restored = Workspace.model_validate_json(state.model_dump_json())
    assert restored.proposal in {proposal}
    restored.decide(Decision(base_revision=0, proposal_id=restored.pending.id, accept=True))
    assert restored.summary().player_class == "DRUID"
    item = apply(restored, TrackCooldown(op="track_cooldown", source=ITEM, show="always"))["d"]
    assert equal(item["load"], FLAGS)
    paladin = apply(
        restored,
        TrackCooldown(op="track_cooldown", spell="paladin/Judgement", show="cooldown"),
        load(alive="clear"),
    )["d"]
    assert paladin["load"]["class_and_spec"]["single"] == 1486
    assert load_filters(paladin) == {"combat": True, "mounted": False}
    back = apply(
        restored,
        TrackSpell(op="track_spell", spell="druid/Rejuvenation", unit="player", caster="mine"),
    )["d"]
    assert back["load"]["class_and_spec"]["single"] == 1484
    assert load_filters(back) == load_filters(paladin)


def test_group_controls_are_member_scoped_and_the_root_is_not_a_recipe():
    state = Workspace.start(Start(mode="create"))
    original = apply(
        state,
        TrackCooldown(op="track_cooldown", source=ITEM, show="always"),
        load(combat=False),
        AddAura(
            op="add_aura", spell="paladin/Judgement", unit="target", settings=(load(alive=False),)
        ),
    )
    assert state.summary("node_2").load == {"combat": False}
    assert state.summary("node_3").load == {"alive": False}
    with pytest.raises(AuraError):
        apply(state, load(mounted=True))
    assert not state.pending
    updated = apply(state, load("node_3", mounted=True))
    assert equal(original["d"], updated["d"])
    assert equal(original["c"][1], updated["c"][1])
    assert state.summary("node_3").load == {"alive": False, "mounted": True}
    assert "Display 3" in state.latest[0]


@pytest.mark.parametrize("paste", [RECIPES["druid"](), item_icon(ITEM)])
def test_class_replacement_clear_and_round_trip(paste):
    state = Workspace.start(Start(mode="edit", paste=paste))
    changed = apply(state, load(**{"class": "MAGE", "mounted": False}))["d"]
    assert changed["load"] == {**class_load.native("MAGE"), "use_mounted": False}
    assert state.summary().player_class == "MAGE" and "Mage" in state.description()
    again = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    assert again.summary().player_class == "MAGE"
    cleared = apply(again, load(**{"class": "clear"}))["d"]
    assert cleared["load"] == {"use_mounted": False} and again.summary().player_class is None
    assert "MAGE to unrestricted" in " ".join(again.latest)


def test_legacy_group_import_flags_affected_members_without_rewriting():
    data = decode(group_preset("paladin"))
    legacy = {"class": {"single": "PALADIN", "multi": {}}, "use_class": True}
    rows = {**data["c"], 1: {**data["c"][1], "load": legacy}}
    paste = encode({**data, "c": rows})
    state = Workspace.start(Start(mode="edit", paste=paste))
    assert "inactive on Display 2." in state.description()
    assert state.export_paste() == paste
    assert state.summary("node_2").player_class is None
    assert class_load.read(decode(state.export_paste())["c"][2]["load"]) == "PALADIN"


def test_legacy_class_is_inactive_until_explicitly_replaced():
    data = decode(RECIPES["druid"]())
    legacy = {"class": {"single": "DRUID", "multi": {}}, "use_class": True, "use_never": True}
    paste = encode({**data, "d": {**data["d"], "load": legacy}})
    state = Workspace.start(Start(mode="edit", paste=paste))
    assert state.summary().player_class is None and "inactive" in state.description()
    assert state.export_paste() == paste
    assert apply(state, load(alive=True))["d"]["load"] == {**legacy, "use_alive": True}
    fixed = apply(state, load(**{"class": "DRUID"}))["d"]
    assert fixed["load"] == {**class_load.native("DRUID"), "use_never": True, "use_alive": True}


@pytest.mark.parametrize("choice", [{"single": 1486}, {"single": 1486, "multi": {1486: True}}])
def test_native_single_variants_survive_other_edits(choice):
    data = decode(RECIPES["druid"]())
    restricted = {"use_class_and_spec": True, "class_and_spec": choice}
    paste = encode({**data, "d": {**data["d"], "load": restricted}})
    state = Workspace.start(Start(mode="edit", paste=paste))
    assert state.summary().player_class == "PALADIN"
    assert apply(state, load(alive=True))["d"]["load"] == {**restricted, "use_alive": True}


def test_unknown_and_ambiguous_class_loads_are_rejected():
    data = decode(RECIPES["druid"]())
    for invalid in (
        {"use_class_and_spec": False},
        {"class_and_spec": {"single": 2, "multi": {}}},
        {"class_and_spec": {"single": "1486", "multi": {}}},
        {"class_and_spec": {"single": 1486, "multi": {1484: True}}},
        {"use_class": True, "class": {"single": "DRUID", "multi": {}}},
    ):
        icon = {**data["d"], "load": {**data["d"]["load"], **invalid}}
        with pytest.raises(AuraError):
            History.start(encode({**data, "d": icon}))


def test_maintained_fa_examples_use_active_class_fields():
    for path in (Path(__file__).parents[1] / "examples").glob("*.txt"):
        data = decode(path.read_text().strip())
        if data["s"] != "1.4.73":
            continue
        for row in [data["d"], *data.get("c", {}).values()]:
            assert "use_class" not in row["load"], path
            if "class_and_spec" in row["load"]:
                assert class_load.read(row["load"]) in class_load.STARTER_SPEC, path


def test_only_catalogue_fields_can_be_changed_and_no_other_load_settings_can_drift():
    row = decode(RECIPES["druid"]())["d"]
    assert set(catalogue.LOAD_IDS) == {"combat", "alive", "mounted"}
    for key in ("class", "never", "use_combat", "triggers", "custom"):
        with pytest.raises(AuraError):
            History.start(RECIPES["druid"]()).apply(
                Proposal(base_revision=0, operations=(load(**{key: True}),))
            )
    for val in (0, 1, None, "false", "all"):
        with pytest.raises(ValidationError):
            load(combat=val)
        with pytest.raises(AuraError):
            data = decode(RECIPES["druid"]())
            invalid = {**row, "load": {**row["load"], "use_combat": val if val is not None else {}}}
            History.start(encode({**data, "d": invalid}))
    with pytest.raises(ValidationError):
        load()
    for changed in ({"use_never": True}, {"use_alive": True}, {"use_combat": False}):
        result = {**row, "load": {**row["load"], "use_combat": True, **changed}}
        with pytest.raises(AuraError):
            check_icon_edit(row, result, (load(combat=True),))
