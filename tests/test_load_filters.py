"""Optional player-state load filters, separately from target and spell selection."""

import pytest
from pydantic import ValidationError

from aura_goblin import catalogue
from aura_goblin.candidate import rejuvenation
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
        rejuvenation(),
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
    assert paladin["load"]["class"]["single"] == "PALADIN"
    assert load_filters(paladin) == {"combat": True, "mounted": False}
    back = apply(
        restored,
        TrackSpell(op="track_spell", spell="druid/Rejuvenation", unit="player", caster="mine"),
    )["d"]
    assert back["load"]["class"]["single"] == "DRUID"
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


def test_only_catalogue_fields_can_be_changed_and_no_other_load_settings_can_drift():
    row = decode(rejuvenation())["d"]
    assert set(catalogue.LOAD_IDS) == {"combat", "alive", "mounted"}
    for key in ("class", "never", "use_combat", "triggers", "custom"):
        with pytest.raises(AuraError):
            History.start(rejuvenation()).apply(
                Proposal(base_revision=0, operations=(load(**{key: True}),))
            )
    for val in (0, 1, None, "false", "all"):
        with pytest.raises(ValidationError):
            load(combat=val)
        with pytest.raises(AuraError):
            data = decode(rejuvenation())
            invalid = {**row, "load": {**row["load"], "use_combat": val if val is not None else {}}}
            History.start(encode({**data, "d": invalid}))
    with pytest.raises(ValidationError):
        load()
    for changed in ({"use_never": True}, {"use_alive": True}, {"use_combat": False}):
        result = {**row, "load": {**row["load"], "use_combat": True, **changed}}
        with pytest.raises(AuraError):
            check_icon_edit(row, result, (load(combat=True),))
