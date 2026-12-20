import pytest
from pydantic import ValidationError

from aura_goblin.codec import decode, encode
from aura_goblin.editing import Proposal, effects, trigger_of
from aura_goblin.history import History
from aura_goblin.paladin import judgement_icon
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Navigate, Start, Turn, Workspace, interpret


def propose(draft, text):
    draft.turn(Turn(base_revision=draft.revision, turn_id="edit", text=text))
    assert draft.pending
    draft.decide(Decision(base_revision=draft.revision, proposal_id=draft.pending.id, accept=True))


@pytest.mark.parametrize("recipe", ["druid", "seal", "moonfire", "judgement"])
def test_compound_edits_and_reimport(recipe):
    draft = Workspace.start(Start(mode="create", recipe=recipe))
    original = draft.versions[0]
    target = recipe in ("moonfire", "judgement")
    assert draft.summary().unit == ("Target" if target else "Player")
    if target:
        assert draft.summary().caster == "Mine only"
    propose(
        draft,
        ("any caster and " if target else "")
        + "grey when missing and countdown 22 and red below 2s and glow below 4s",
    )
    edited = draft.versions[-1]
    icon = decode(edited)["d"]
    assert icon["uid"] == decode(original)["d"]["uid"]
    assert effects(icon) == (4, 2)
    assert trigger_of(icon)["secretShowOn"] == "showAlways"
    if target:
        assert "nativeFilters" not in trigger_of(icon)
        assert trigger_of(icon)["debuffType"] == "HARMFUL"
    assert draft.revision == 1
    assert Workspace.start(Start(mode="edit", paste=edited)).summary() == draft.summary()
    draft.navigate(Navigate(direction="undo", base_revision=1))
    assert draft.current().current.paste == original
    draft.navigate(Navigate(direction="redo", base_revision=2))
    assert draft.current().current.paste == edited
    propose(draft, "missing only")
    assert draft.summary().visibility == "Only when missing"
    assert "inactive" in draft.summary().description
    propose(draft, "active only and countdown off")
    assert draft.summary().red_below is None
    assert draft.summary().countdown == "Off"
    assert draft.summary().glow == 4
    propose(draft, "countdown on")
    assert draft.summary().countdown == "22 px"
    assert len(decode(draft.versions[-1])["d"]["subRegions"]) == len(icon["subRegions"])


@pytest.mark.parametrize(
    "instruction",
    [
        "missing only and red below 1s",
        "missing only and countdown 24",
        "countdown off and red below 1s",
        "missing only and glow below 6s",
        "countdown 4",
        "countdown 81",
    ],
)
def test_incompatible_edits_are_atomic(instruction):
    draft = Workspace.start(Start(mode="create", recipe="druid"))
    before = draft.versions.copy()
    with pytest.raises((AuraError, ValidationError)):
        propose(draft, instruction)
    assert draft.versions == before and draft.pending is None


def test_timer_changes_never_touch_paladin_labels_or_custom_code():
    draft = Workspace.start(Start(mode="create", recipe="judgement"))
    before = decode(draft.versions[0])["d"]
    propose(draft, "red below 3 and countdown 30")
    data = decode(draft.versions[-1])
    icon = data["d"]
    for index in (3, 4):
        assert equal(before["subRegions"][index], icon["subRegions"][index])
    rule = icon["conditions"][1]
    assert rule["changes"][1]["property"] == "sub.2.text_color"
    bad = {**rule, "changes": {1: {**rule["changes"][1], "property": "sub.3.text_color"}}}
    for change in (
        {"conditions": {1: bad}},
        {"conditions": {1: rule, 2: rule}},
        {"subRegions": {**icon["subRegions"], 2: {**icon["subRegions"][2], "custom": "private"}}},
    ):
        with pytest.raises(AuraError):
            History.start(encode({**data, "d": {**icon, **change}}))
    h = History.start(draft.versions[-1])
    assert (
        h.apply(
            Proposal(base_revision=0, operations=tuple(interpret("red below 3 and countdown 30")))
        )
        is h
    )
    propose(draft, "any caster and red off and grey when missing")
    assert draft.summary().red_below is None
    assert draft.summary().countdown == "30 px"


def test_never_load_imports_edit_and_summary():
    data = decode(judgement_icon())
    paste = encode({**data, "d": {**data["d"], "load": {**data["d"]["load"], "use_never": True}}})
    draft = Workspace.start(Start(mode="edit", paste=paste))
    assert draft.summary().never_load and "Never load is on" in draft.summary().description
    propose(draft, "size 60")
    assert decode(draft.versions[-1])["d"]["load"]["use_never"] is True
    assert draft.summary().never_load and draft.summary().width == 60
    assert not Workspace.start(Start(mode="create", recipe="judgement")).summary().never_load


def test_own_rejuvenation_can_become_any_caster():
    draft = Workspace.start(Start(mode="create", recipe="druid"))
    propose(draft, "any caster")
    assert draft.summary().caster == "Any caster" and draft.summary().recipe == "spell"
    propose(draft, "mine only")
    assert draft.summary().recipe == "druid"
