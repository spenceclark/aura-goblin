"""Absence and remaining time are independent conditions on aura icons."""

import pytest
from pydantic import ValidationError

from aura_goblin import catalogue
from aura_goblin.codec import decode
from aura_goblin.design import Create, Edit, compile_design
from aura_goblin.editing import check_icon
from aura_goblin.inference import Response
from aura_goblin.validation import AuraError, UnsupportedBehaviour
from aura_goblin.workspace import Decision, Navigate, Start, Workspace


def accept(state, **changes):
    design = Edit(type="edit", target="root", **changes)
    state.propose(compile_design(design, state.revision, set()))
    assert state.pending
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())["d"]


def test_replace_expiry_with_absence_reimport_and_undo():
    state = Workspace.start(Start(mode="create", recipe="druid"))
    before = accept(state, visibility="always", glow_below=1)
    saved = state.export_paste()
    after = accept(state, glow_when_missing=True, glow_below="clear")
    assert before["uid"] == after["uid"]
    assert before["triggers"] == after["triggers"]
    assert before["subRegions"] == after["subRegions"]
    grey, glow = after["conditions"].values()
    assert grey["changes"][1]["property"] == "desaturate"
    assert glow["check"] == dict(trigger=1, variable="faAuraActive", value=0)
    index = next(i for i, layer in after["subRegions"].items() if layer["type"] == "subglow")
    assert glow["changes"] == {1: dict(property=f"sub.{index}.glow", value=True)}
    imported = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    summary = imported.summary()
    assert summary.glow_when_missing and summary.glow is None
    assert "glows while the aura is missing" in summary.description
    accept(imported, glow_when_missing=False)
    assert not imported.summary().glow_when_missing
    assert imported.summary().visibility == "Grey when missing"
    state.navigate(Navigate(base_revision=state.revision, direction="undo"))
    assert state.export_paste() == saved


def test_combined_effects_have_independent_layers_and_removal():
    state = Workspace.start(Start(mode="create", recipe="druid"))
    first = accept(
        state, glow_when_missing=True, glow_below=4, countdown=dict(size=19, red_below=2)
    )
    assert state.summary().visibility == "Grey when missing"
    assert len(first["conditions"]) == 4
    assert len([p for p in first["subRegions"].values() if p["type"] == "subglow"]) == 2
    assert first["conditions"][1]["changes"] != first["conditions"][4]["changes"]
    for corrupt in ("boolean", "duplicate", "shared"):
        rules = dict(first["conditions"])
        bad = {**first, "conditions": rules}
        if corrupt == "boolean":
            rules[4] = {**rules[4], "check": {**rules[4]["check"], "value": False}}
        elif corrupt == "duplicate":
            rules[3] = rules[4]
        else:
            rules[4] = {**rules[4], "changes": rules[1]["changes"]}
        with pytest.raises(AuraError):
            check_icon(bad)
    accept(state, glow_when_missing=False)
    assert state.summary().glow == 4 and state.summary().red_below == 2
    assert accept(state, glow_when_missing=True) == first
    accept(state, visibility="missing")
    assert state.summary().glow_when_missing
    accept(state, visibility="active")
    assert not state.summary().glow_when_missing and state.summary().glow == 4


@pytest.mark.parametrize(
    "settings",
    [
        dict(type="aura", unit="player", spell="priest/Renew", visibility="active"),
        dict(type="aura", unit="player", spell="id/11196", aura_type="debuff"),
        dict(type="aura", unit="player", spell="priest/Renew", display=dict(type="bar")),
    ],
)
def test_unsupported_reminders_never_become_expiry_rules(settings):
    state = Workspace.start(Start(mode="create"))
    design = Create(type="create", icons=[dict(**settings, glow_when_missing=True)])
    with pytest.raises(UnsupportedBehaviour):
        state.propose(compile_design(design, 0, {settings["spell"]}))
    assert not state.pending and state.empty


def test_catalogue_and_proposal_contract():
    for selected, writable in (
        ("aura", True),
        ("cooldown", False),
        ("active_only", False),
        ("duration_aura", False),
    ):
        [rule] = catalogue.discover("condition", "glow when missing", selected=selected)["matches"]
        assert rule["writable"] is writable and rule["via"] == "glow_when_missing"
    proposal = dict(
        kind="propose", base_revision=0, design=dict(type="edit", target="root", glow_below=1)
    )
    with pytest.raises(ValidationError, match="requested behaviour"):
        Response.model_validate(dict(result=proposal))
    assert (
        Response.model_validate(
            dict(result=proposal | dict(unmet_request="Cannot match that state."))
        ).result.kind
        == "ask"
    )
