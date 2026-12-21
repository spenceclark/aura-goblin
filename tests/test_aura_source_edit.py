"""Retarget an aura without copying its appearance or changing who can load it."""

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from aura_goblin.api import create_app
from aura_goblin.codec import decode, encode
from aura_goblin.compatibility import PACK
from aura_goblin.design import Aura, Create, Edit, Revise, compile_design
from aura_goblin.editing import (
    SetAuraSource,
    aura_ids,
    check_icon_edit,
    trigger_kind,
    trigger_of,
)
from aura_goblin.recipes import RECIPES
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

FORT = "priest/Power Word: Fortitude"
PRAYER = "priest/Prayer of Fortitude"
IDS = (1243, 1244, 1245, 2791, 10937, 10938)
JUDGEMENT = "paladin/Judgement"


def apply(state, design, *keys):
    state.propose(compile_design(design, state.revision, set(keys)))
    assert state.pending
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def make(*icons):
    state = Workspace.start(Start(mode="create"))
    apply(state, Create(type="create", icons=list(icons)), "id/1243", FORT)
    return state.export_paste()


def test_exact_to_family_with_any_caster_preserves_import_and_restores_on_undo():
    paste = make(
        dict(
            type="aura",
            spell="id/1243",
            unit="player",
            aura_type="buff",
            caster="mine",
            visibility="always",
            load={"class": "DRUID", "combat": False},
            countdown={"size": 16},
            size={"width": 36, "height": 36},
            aura_filters={"include_dispel_types": ["Magic"]},
            glow_below=8,
        ),
        dict(type="cooldown", source={"type": "equipment_slot", "slot": 13}, show="always"),
    )
    data = decode(paste)
    first = data["c"][1]
    entries = first["triggers"]
    primary = {**trigger_of(first), "names": {}, "spellIds": {}}
    before = {
        **first,
        "id": "My private display",
        "load": {**first["load"], "use_never": True},
        "triggers": {**entries, 1: {**entries[1], "trigger": primary}},
    }
    paste = encode({**data, "c": {**data["c"], 1: before}})
    state = Workspace.start(Start(mode="edit", paste=paste))
    revision = Revise.model_validate(
        dict(type="revise", edits=[dict(type="edit", target="node_2", spell=FORT, caster="any")])
    )
    state.propose(compile_design(revision, 0, {FORT}))
    assert state.export_paste() == paste
    review = " ".join(state.pending.changes)
    assert "all 6 listed ranks" in review and "Any caster" in review
    assert "My private display" not in review
    state = Workspace.model_validate_json(state.model_dump_json())
    state.decide(Decision(base_revision=0, proposal_id=state.pending.id, accept=True))
    updated = decode(state.export_paste())
    assert equal(data["d"], updated["d"]) and equal(data["c"][2], updated["c"][2])
    current = updated["c"][1]
    expected = {**primary, "auraspellids": dict(enumerate(map(str, IDS), 1))}
    del expected["nativeFilters"]
    assert equal(
        current, {**before, "triggers": {**entries, 1: {**entries[1], "trigger": expected}}}
    )
    restored = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    assert restored.summary("node_2").caster == "Any caster"
    state.navigate(Navigate(base_revision=1, direction="undo"))
    assert state.export_paste() == paste
    state.navigate(Navigate(base_revision=2, direction="redo"))
    assert equal(decode(state.export_paste()), updated)


@pytest.mark.parametrize("display", [None, {"type": "bar"}, {"type": "text"}])
def test_duration_to_named_families_to_spell_retains_appearance_and_caster(display):
    paste = make(
        dict(
            type="duration_aura",
            match_by_duration=dict(operator="=", seconds=60),
            aura_type="buff",
            unit="player",
            caster="mine",
            display=display,
        )
    )
    original = decode(paste)["d"]
    state = Workspace.start(Start(mode="edit", paste=paste))
    change = Edit(type="edit", target="root", spells=(FORT, PRAYER))
    multi = apply(state, change, FORT, PRAYER)["d"]
    assert trigger_kind(multi) == "rank"
    assert equal(multi, {**original, "triggers": multi["triggers"]})
    assert trigger_of(multi)["nativeFilters"] == {"PLAYER": True}
    assert "secretUseTotal" not in trigger_of(multi)
    assert list(trigger_of(multi)["auraRankSpellIDs"].values()) == ["1243", "21562"]
    reimported = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    single = apply(reimported, Edit(type="edit", target="root", spell=FORT), FORT)["d"]
    assert trigger_kind(single) == "spell"
    assert aura_ids(single) == IDS
    assert equal(single, {**original, "triggers": single["triggers"]})
    assert trigger_of(single)["nativeFilters"] == {"PLAYER": True}
    assert "auraRankSpellIDs" not in trigger_of(single)


def test_named_effect_can_be_changed_and_checked_against_approved_proposal():
    original = RECIPES["judgement"]()
    before = decode(original)["d"]
    state = Workspace.start(Start(mode="edit", paste=original))
    edit = Edit(type="edit", target="root", spell=JUDGEMENT, effect="Judgement of Wisdom")
    result = apply(state, edit, JUDGEMENT)["d"]
    assert trigger_of(result)["auraRankSpellIDs"] == {1: "Judgement of Wisdom"}
    assert equal(result, {**before, "triggers": result["triggers"]})
    wrong = SetAuraSource(op="set_aura_source", spell=JUDGEMENT, effect="Judgement of Light")
    with pytest.raises(AuraError, match="approved edit"):
        check_icon_edit(before, result, (wrong,))
    spell = "druid/Moonfire"
    switched = apply(state, Edit(type="edit", target="root", spell=spell), spell)["d"]
    assert trigger_kind(switched) == "spell"
    assert equal(switched, {**before, "triggers": switched["triggers"]})


def test_no_retargeting_cooldowns_incompatible_units_or_newer_schemas():
    state = Workspace.start(Start(mode="create", recipe="spell", track="cooldown", spell=FORT))
    with pytest.raises(AuraError, match="existing aura"):
        apply(state, Edit(type="edit", target="root", spell=FORT), FORT)
    state = Workspace.start(Start(mode="create", recipe="druid"))
    with pytest.raises(AuraError, match="unit"):
        apply(state, Edit(type="edit", target="root", spell=JUDGEMENT), JUDGEMENT)
    data = decode(state.export_paste())
    new = {**data["d"], "internalVersion": PACK.schema_version + 1}
    newer = Workspace.start(Start(mode="edit", paste=encode({**data, "d": new})))
    with pytest.raises(AuraError, match="schema"):
        apply(newer, Edit(type="edit", target="root", spell=FORT), FORT)


@pytest.mark.parametrize("source", [dict(spell=PRAYER), dict(spells=[FORT, PRAYER])])
def test_every_requested_source_must_be_offered_even_in_a_nested_revision(source):
    edit = Edit(type="edit", target="node_2", **source)
    for design in edit, Revise(type="revise", edits=[edit]):
        with pytest.raises(AuraError, match="offered"):
            compile_design(design, 0, {FORT})


@pytest.mark.parametrize(
    "fields",
    [
        dict(spell=FORT, spells=[FORT, PRAYER]),
        dict(spell=FORT, effect="any"),
        dict(effect="Judgement of Wisdom"),
        dict(spell=FORT, source=dict(type="item", item_id=12345)),
        dict(spell=FORT, match_by_duration=dict(operator="=", seconds=60)),
        dict(spells=[FORT, "id/1234"]),
    ],
)
def test_reject_mixed_sources(fields):
    with pytest.raises(ValidationError):
        Edit(type="edit", target="root", **fields)


def test_customize_can_select_a_family_on_a_saved_exact_id_with_default_caster(tmp_path):
    aura = Aura(type="aura", spell="id/1243", unit="player", aura_type="buff")
    assert aura.caster == "any"
    paste = make(aura)
    with TestClient(create_app(tmp_path / "ui.db")) as client:
        state = client.post("/sessions", json=dict(mode="edit", paste=paste)).json()
        url = f"/sessions/{state['id']}"
        review = client.post(
            url + "/customize",
            json=dict(
                base_revision=0,
                catalogue_id=state["catalogue_id"],
                design=dict(type="edit", target="root", spell=FORT),
            ),
        )
        assert review.status_code == 200, review.text
        applied = client.post(
            url + "/decisions",
            json=dict(base_revision=0, proposal_id=review.json()["pending"]["id"], accept=True),
        )
        assert applied.status_code == 200
        result = client.post(url + "/export", json=dict(base_revision=1)).json()
        icon = decode(result["paste"])["d"]
        assert aura_ids(icon) == IDS and "nativeFilters" not in trigger_of(icon)
