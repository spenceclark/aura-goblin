"""Pin named Judgement effects independently from the spellbook cast."""

import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from aura_goblin import inference as ai
from aura_goblin.api import create_app
from aura_goblin.codec import decode
from aura_goblin.compatibility import PACK
from aura_goblin.editing import (
    AddAura,
    Caster,
    Proposal,
    TrackSpell,
    check_icon_edit,
    trigger_kind,
    trigger_of,
)
from aura_goblin.recipes import RECIPES
from aura_goblin.serialization import AuraError
from aura_goblin.spells import mapped_icon
from aura_goblin.workspace import Decision, Navigate, Start, Workspace, summarize

KEY = "paladin/Judgement"
WISDOM = "Judgement of Wisdom"
LIGHT = "Judgement of Light"
AURA = dict(type="aura", spell=KEY, caster="mine", unit="target")


def accept(state):
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def test_a_repeated_model_entry_requires_a_distinct_display_name():
    icon = AURA | dict(effect="any", display_name="My Judgement")
    design = dict(type="extend", group_name="Paladin", icons=[icon, icon])
    result = dict(kind="propose", unmet_request=None, base_revision=0, design=design)
    with pytest.raises(ValidationError, match="distinct names"):
        ai.Response.model_validate(dict(result=result))
    design["icons"][1] = icon | dict(display_name="Second Judgement")
    ai.Response.model_validate(dict(result=result))


def test_clarified_effect_family_after_an_overly_narrow_question(pytestconfig):
    """Exercise the follow-up even if a fresh model usually goes straight to a proposal."""
    state = Workspace.start(Start(mode="create", recipe="spell", spell="paladin/Blessing of Might"))
    before = state.document().displays[0]
    ai.handle_reply(
        state,
        ai.context(state, "add judgement icon next to it"),
        ai.Ask(question="Which Judgement debuff should the new icon track on your target?"),
    )
    prompt = ai.context(state, "My own Judgement debuffs on my target, while active.")
    assert (
        next(s for s in json.loads(prompt)["spells"] if s["key"] == KEY)["aura"]["default_effect"]
        == "any"
    )
    if pytestconfig.getoption("--m1-live"):
        agent = ai.configured()
        assert agent
        result = asyncio.run(agent.respond(prompt))
        assert result.cost is not None and result.requests <= 2
        assert isinstance(result.reply, ai.Propose), result.reply
        ai.handle_reply(state, prompt, result.reply, result.hits)
    else:
        design = dict(
            type="extend",
            group_name="Paladin",
            icons=[AURA | dict(effect="any", display_name="Judgements")],
        )
        ai.handle_reply(
            state, prompt, ai.Propose.model_validate(dict(base_revision=0, design=design))
        )
    rows = accept(state)["c"]
    assert len(rows) == 2 and rows[1]["uid"] == before.uid
    trigger = trigger_of(rows[2])
    assert list(trigger["auraRankSpellIDs"].values()) == list(
        PACK.effects["paladin/Judgement"].names
    )
    assert trigger["unit"] == "target" and trigger["nativeFilters"] == {"PLAYER": True}
    assert trigger["secretShowOn"] == "showOnActive"


@pytest.mark.parametrize("extend", [True, False])
def test_explicit_any_matches_the_full_reviewed_family(extend):
    state = Workspace.start(Start(mode="create", recipe="druid" if extend else None))
    prompt = ai.context(state, "My own Judgement debuffs on my target, while active.")
    design = dict(type="extend" if extend else "create", icons=[AURA | dict(effect="any")])
    reply = ai.Propose.model_validate(dict(base_revision=0, design=design))
    ai.handle_reply(state, prompt, reply)
    result = accept(state)
    trigger = trigger_of(result["c"][2] if extend else result["d"])
    assert trigger["nativeFilters"] == {"PLAYER": True}
    assert list(trigger["auraRankSpellIDs"].values()) == list(
        PACK.effects["paladin/Judgement"].names
    )


@pytest.mark.parametrize("name", PACK.effects["paladin/Judgement"].names)
def test_one_named_effect_and_cast_cooldown_remain_distinct(name):
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, f"Show {name} and the cooldown of Judgement")
    entry = next(s for s in json.loads(prompt)["spells"] if s["key"] == KEY)
    assert name in entry["aura"]["one_icon_matches_any_of"]
    icons = [
        AURA | dict(effect=name),
        dict(type="cooldown", spell=KEY, show="always"),
        AURA | dict(caster="any", effect=name),
    ]
    design = dict(type="create", icons=icons)
    reply = ai.Propose.model_validate(dict(base_revision=0, design=design))
    ai.handle_reply(state, prompt, reply)
    assert name in " ".join(state.pending.changes) and state.empty
    first, timer, third = accept(state)["c"].values()
    assert trigger_of(timer)["spellName"] == 20271
    assert "auraRankSpellIDs" not in trigger_of(timer)
    for member in (first, third):
        target = trigger_of(member)
        assert target["secretUseRankSpellIDs"] and target["auraRankSpellIDs"] == {1: name}
        assert not target["secretUseSpellIDs"] and not target["auraspellids"]
        assert target["unit"] == "target" and target["debuffType"] == "HARMFUL"
        assert summarize(member, None).spell == name
    assert trigger_of(first)["nativeFilters"] == {"PLAYER": True}
    assert "nativeFilters" not in trigger_of(third)


def test_import_caster_edit_and_undo_keep_the_filter():
    original = (
        (Path(__file__).parents[1] / "examples" / "m2-judgement-wisdom.txt").read_text().strip()
    )
    state = Workspace.start(Start(mode="edit", paste=original))
    assert state.summary().spell == WISDOM
    assert state.summary().caster == "Mine only"
    state.propose(Proposal(base_revision=0, operations=(Caster(op="set_caster", caster="any"),)))
    trigger = trigger_of(accept(state)["d"])
    assert trigger["auraRankSpellIDs"] == {1: WISDOM} and "nativeFilters" not in trigger
    state.navigate(Navigate(direction="undo", base_revision=1))
    assert state.export_paste() == original


def test_switching_a_new_draft_reports_effect_changes():
    state = Workspace.start(Start(mode="create", recipe="judgement"))
    for effect in (WISDOM, LIGHT, None):
        op = TrackSpell(op="track_spell", spell=KEY, unit="target", caster="mine", effect=effect)
        state.propose(Proposal(base_revision=state.revision, operations=(op,)))
        assert (effect or "any listed Judgement") in " ".join(state.pending.changes)
        trigger = trigger_of(accept(state)["d"])
        expected = [effect] if effect else list(PACK.effects["paladin/Judgement"].names)
        assert list(trigger["auraRankSpellIDs"].values()) == expected


@pytest.mark.parametrize(
    "names", [{1: "Unknown"}, {1: "20271"}, {1: WISDOM, 2: WISDOM}, {2: WISDOM}]
)
def test_unreviewed_filters_do_not_match_a_recipe(names):
    row = decode(RECIPES["judgement"]())["d"]
    trigger = {**trigger_of(row), "auraRankSpellIDs": names}
    modified = {
        **row,
        "triggers": {**row["triggers"], 1: {**row["triggers"][1], "trigger": trigger}},
    }
    with pytest.raises(AuraError):
        trigger_kind(modified)


def test_filter_changes_require_a_reviewed_spell_switch():
    old = decode(mapped_icon(KEY, WISDOM, target=True, own_only=True))["d"]
    new = decode(mapped_icon(KEY, LIGHT, target=True, own_only=False))["d"]
    with pytest.raises(AuraError, match="named aura filter"):
        check_icon_edit(
            old, {**old, "triggers": new["triggers"]}, (Caster(op="set_caster", caster="any"),)
        )
    with pytest.raises(ValidationError):
        AddAura(op="add_aura", spell=KEY, kind="cooldown", effect=WISDOM)


@pytest.mark.parametrize(
    "patch",
    [
        dict(spell="druid/Moonfire"),
        dict(spell="druid/Moonfire", effect="any"),
        dict(unit="player"),
        dict(spell="id/20271"),
        dict(effect="Judgement"),
        dict(effect="Judgement of Whatever"),
        dict(effect=[LIGHT, LIGHT]),
        dict(effect=[LIGHT, "Unknown"]),
    ],
)
def test_design_rejects_unavailable_effects(patch):
    with pytest.raises(ValidationError):
        ai.Propose.model_validate(
            dict(
                base_revision=0,
                design=dict(type="create", icons=[AURA | dict(effect=WISDOM) | patch]),
            )
        )


@pytest.mark.parametrize("display", [None, {"type": "bar"}, {"type": "text", "format": "name"}])
def test_local_picker_exposes_and_applies_the_same_effects(tmp_path, display):
    with TestClient(create_app(tmp_path / "effects.db")) as client:
        choices = {option["key"]: option["effects"] for option in client.get("/spells").json()}
        assert (
            choices[KEY] == list(PACK.effects["paladin/Judgement"].names)
            and not choices["druid/Moonfire"]
        )
        draft = client.post("/sessions", json=dict(mode="create")).json()
        url = "/sessions/" + draft["id"]
        member = AURA | dict(effect=WISDOM, display=display)
        request = dict(
            base_revision=0,
            catalogue_id=draft["catalogue_id"],
            design=dict(type="create", icons=[member]),
        )
        review = client.post(url + "/customize", json=request)
        assert review.status_code == 200, review.text
        pending = review.json()["pending"]
        assert WISDOM in " ".join(pending["changes"])
        result = client.post(
            url + "/decisions", json=dict(base_revision=0, proposal_id=pending["id"], accept=True)
        )
        assert result.json()["summary"]["spell"] == WISDOM
        paste = client.post(url + "/export", json={"base_revision": 1}).json()["paste"]
        assert trigger_of(decode(paste)["d"])["auraRankSpellIDs"] == {1: WISDOM}


def test_direct_picker_tracks_all_effects_by_default_and_preserves_explicit_ids():
    named = Workspace.start(Start(mode="create", recipe="spell", spell=KEY, unit="target"))
    trigger = trigger_of(decode(named.export_paste())["d"])
    assert list(trigger["auraRankSpellIDs"].values()) == list(
        PACK.effects["paladin/Judgement"].names
    )
    exact = Workspace.start(Start(mode="create", recipe="spell", spell_id=20271, unit="target"))
    assert trigger_of(decode(exact.export_paste())["d"])["auraspellids"] == {1: "20271"}
