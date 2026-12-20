"""Native icon properties through review, persistence, import and edits."""

import pytest
from pydantic import ValidationError

from aura_goblin import catalogue
from aura_goblin.candidate import rejuvenation
from aura_goblin.codec import decode, encode
from aura_goblin.cooldowns import cooldown_icon
from aura_goblin.editing import (
    AddAura,
    CooldownShow,
    Proposal,
    SetProperties,
    TrackCooldown,
    TrackSpell,
    check_icon_edit,
    recipe_of,
    verify_reexport,
)
from aura_goblin.history import History
from aura_goblin.paladin import seal_icon
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

COOLDOWN = TrackCooldown(op="track_cooldown", spell="paladin/Judgement", show="always")


def settings(target="root", **values):
    return SetProperties(op="set_properties", properties=values, target=target)


def approve(state, *ops):
    state.propose(Proposal(base_revision=state.revision, operations=ops))
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def test_cooldown_property_review_persistence_and_reimport():
    state = Workspace.start(Start(mode="create"))
    native = settings(zoom=0.2, cooldownEdge=True)
    proposal = Proposal(base_revision=0, operations=(COOLDOWN, native))
    state.propose(proposal)
    assert state.empty
    line = state.pending.changes[0]
    assert "20%" in line and catalogue.label("cooldownEdge") in line
    # A reviewed proposal survives a session reload and deduplication of answer choices.
    with pytest.raises(TypeError):
        native.properties["zoom"] = 1
    restored = Workspace.model_validate_json(state.model_dump_json())
    assert restored.proposal in {proposal}
    restored.decide(Decision(base_revision=0, proposal_id=restored.pending.id, accept=True))
    paste = restored.export_paste()
    original = decode(paste)["d"]
    assert original["zoom"] == 0.2 and original["cooldownEdge"] is True
    assert "cooldownSwipe" not in original

    edit = Workspace.start(Start(mode="edit", paste=paste))
    assert edit.summary().properties == catalogue.defaults() | dict(native.properties)
    edit.propose(Proposal(base_revision=0, operations=(native,)))
    assert not edit.pending
    changed = approve(
        edit,
        settings(zoom=0.35, cooldownSwipe=False),
        CooldownShow(op="set_cooldown_show", show="ready"),
    )["d"]
    assert changed["zoom"] == 0.35 and changed["cooldownEdge"] is True
    assert changed["cooldownSwipe"] is False and "swipe and numbers" not in edit.description()
    assert any("20%" in line and "35%" in line for line in edit.latest)
    assert any(catalogue.label("cooldownSwipe") in line for line in edit.latest)
    assert changed["uid"] == original["uid"]
    edit.navigate(Navigate(base_revision=1, direction="undo"))
    assert edit.export_paste() == paste
    edit.navigate(Navigate(base_revision=2, direction="redo"))
    assert equal(decode(edit.export_paste())["d"], changed)


@pytest.mark.parametrize("make", [rejuvenation, seal_icon])
def test_aura_properties_preserve_conditions_and_subregions(make):
    state = Workspace.start(Start(mode="edit", paste=make()))
    original = state.document()
    values = dict(zoom=0.45, cooldownEdge=True, cooldownSwipe=False)
    changed = approve(state, settings(**values))["d"]
    assert equal(changed, {**original.original["d"], **values})
    assert state.summary().properties == values
    assert len(state.latest) == 3
    assert recipe_of(changed) == recipe_of(original.original["d"])
    with pytest.raises(AuraError):
        verify_reexport(original, state.document())
    verify_reexport(state.document(), History.start(state.export_paste()).current)


def test_mixed_group_scopes_changes_to_one_member_and_rejects_group_targets():
    state = Workspace.start(Start(mode="create"))
    member = AddAura(
        op="add_aura",
        spell="paladin/Blessing of Might",
        settings=(settings(zoom=0.1),),
    )
    old = approve(state, COOLDOWN, settings(cooldownEdge=True), member)
    assert old["c"][1]["cooldownEdge"] is True and old["c"][2]["zoom"] == 0.1
    assert state.node_views()[2].summary.properties["zoom"] == 0.1
    with pytest.raises(AuraError):
        state.propose(Proposal(base_revision=1, operations=(settings(zoom=1),)))
    assert not state.pending
    result = approve(state, settings("node_3", cooldownSwipe=False))
    assert equal(result["d"], old["d"])
    assert equal(result["c"][1], old["c"][1])
    assert equal(result["c"][2], {**old["c"][2], "cooldownSwipe": False})


def test_switch_preserves_explicit_properties_and_no_op_does_not_add_defaults():
    state = Workspace.start(Start(mode="create", recipe="druid"))
    original = state.export_paste()
    state.propose(Proposal(base_revision=0, operations=(settings(**catalogue.defaults()),)))
    assert not state.pending and state.export_paste() == original
    approve(state, settings(zoom=1, cooldownEdge=True))
    cooldown = approve(state, COOLDOWN)["d"]
    assert cooldown["zoom"] == 1 and cooldown["cooldownEdge"] is True
    aura = TrackSpell(op="track_spell", spell="druid/Rejuvenation", unit="player", caster="mine")
    changed = approve(state, aura, settings(zoom=0))["d"]
    assert changed["zoom"] == 0 and changed["cooldownEdge"] is True
    assert type(changed["zoom"]) is int


@pytest.mark.parametrize(
    "bad",
    [
        {"zoom": True},
        {"zoom": 1.1},
        {"zoom": -0.01},
        {"zoom": 0.125},
        {"cooldownEdge": 1},
        {"cooldownSwipe": 0},
        {"zoom": 0.2, "custom": True},
        {"triggers.1.trigger.custom": True},
        {"uid": True},
    ],
)
def test_invalid_properties_rejected_before_commit_and_on_import(bad):
    paste = cooldown_icon("Shield", "PRIEST", (17,))
    state = Workspace.start(Start(mode="edit", paste=paste))
    with pytest.raises(AuraError):
        state.propose(Proposal(base_revision=0, operations=(settings(**bad),)))
    assert not state.pending and state.export_paste() == paste
    data = decode(paste)
    with pytest.raises(AuraError):
        History.start(encode({**data, "d": {**data["d"], **bad}}))


def test_empty_or_extra_changes_are_rejected():
    with pytest.raises(ValidationError):
        settings()
    old = decode(rejuvenation())["d"]
    for changed in ({"zoom": 0.21}, {"zoom": 0.2, "cooldownEdge": True}):
        with pytest.raises(AuraError):
            check_icon_edit(old, {**old, **changed}, (settings(zoom=0.2),))
