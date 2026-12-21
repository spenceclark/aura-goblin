import pytest
from fastapi.testclient import TestClient

from aura_goblin.api import create_app
from aura_goblin.codec import decode
from aura_goblin.conversion import assess, convert
from aura_goblin.document import inspect
from aura_goblin.editing import Caster, Glow, Proposal, Resize, Visibility, trigger_kind
from aura_goblin.history import History
from aura_goblin.serialization import AuraError
from aura_goblin.spells import by_key, catalog, family, spell_icon
from aura_goblin.workspace import Start, Workspace, summarize


def icon_of(paste):
    return decode(paste)["d"]


def test_catalog_is_pinned_and_complete():
    spells = catalog().spells
    assert len(spells) == 522 and len(by_key()) == len(spells)
    assert by_key()["paladin/Blessing of Might"].ids == (
        19740,
        19834,
        19835,
        19836,
        19837,
        19838,
        25291,
    )
    assert family((25780,)).name == "Righteous Fury"


def test_spell_icon_tracks_every_rank_and_is_editable():
    paste = spell_icon("paladin/Blessing of Might", None, target=False, own_only=False)
    icon = icon_of(paste)
    trigger = icon["triggers"][1]["trigger"]
    assert [int(v) for v in trigger["auraspellids"].values()] == list(
        by_key()["paladin/Blessing of Might"].ids
    )
    assert trigger["unit"] == "player" and "nativeFilters" not in trigger
    assert icon["load"]["class_and_spec"]["single"] == 1486 and icon["id"].startswith(
        "Blessing of Might"
    )
    assert trigger_kind(icon) == "spell"
    history = History.start(paste).apply(
        Proposal(
            base_revision=0,
            operations=(
                Resize(op="resize", width=40, height=40),
                Caster(op="set_caster", caster="mine"),
                Visibility(op="set_visibility", mode="always"),
                Glow(op="set_expiry_glow", below_seconds=3),
            ),
        )
    )
    edited = history.current.original["d"]
    assert edited["triggers"][1]["trigger"]["nativeFilters"] == {"PLAYER": True}
    summary = summarize(edited, "1.4.73")
    assert summary.recipe == "spell" and "Blessing of Might on yourself" in summary.description
    assert summary.caster == "Mine only" and summary.glow == 3


def test_exact_spell_id_icon_has_no_class_and_names_itself_safely():
    icon = icon_of(spell_icon(None, 1234321, target=True, own_only=True))
    assert icon["id"] == "Spell 1234321" and icon["load"] == {}
    assert trigger_kind(icon) == "spell"
    assert "spell 1234321 on your target (your casts only)" in summarize(icon, None).description


def test_starter_identity_does_not_control_the_trigger_kind():
    from aura_goblin.recipes import RECIPES

    assert {name: trigger_kind(icon_of(make())) for name, make in RECIPES.items()} == {
        "druid": "spell",
        "moonfire": "spell",
        "seal": "rank",
        "judgement": "effect",
    }


@pytest.mark.parametrize(
    ("spell", "spell_id", "message"),
    [
        (None, None, "Choose a spell"),
        ("druid/Rejuvenation", 774, "Choose a spell"),
        ("druid/Nope", None, "Unknown spell"),
    ],
)
def test_spell_choice_is_validated(spell, spell_id, message):
    with pytest.raises(AuraError, check=lambda error: message in str(error)):
        spell_icon(spell, spell_id, target=False, own_only=False)


def test_unknown_layouts_are_still_refused():
    icon = dict(icon_of(spell_icon(None, 774, target=False, own_only=False)))
    icon["load"] = {"use_class": True, "class": {"single": "DEATHKNIGHT", "multi": {}}}
    with pytest.raises(AuraError):
        trigger_kind(icon)


def test_converted_icons_are_now_fully_editable():
    import sys
    from pathlib import Path

    sys.path.insert(0, str(Path(__file__).parents[1] / "tools"))
    from conversion_cases import weakauras_group

    doc = inspect(weakauras_group())
    review = assess(doc)
    choices = {"node_2": "omit", "node_3": "rebuild", "node_4": "rebuild", "node_5": "omit"}
    out = inspect(convert(doc, choices, review.review_id).paste)
    state = Workspace.start(Start(mode="edit", paste=out.paste))
    views = state.node_views()
    assert all(view.summary and view.summary.recipe == "spell" for view in views[1:])
    assert "Righteous Fury on yourself" in views[1].summary.description


def test_spell_api_creates_an_icon(tmp_path):
    with TestClient(create_app(tmp_path / "spells.db")) as client:
        options = client.get("/spells").json()
        assert len(options) == 522 and {"key", "label", "player_class", "ranks"} <= set(options[0])
        view = client.post(
            "/sessions",
            json={
                "mode": "create",
                "recipe": "spell",
                "spell": "priest/Power Word: Fortitude",
                "unit": "player",
            },
        )
        assert view.status_code == 201, view.text
        assert view.json()["summary"]["recipe"] == "spell"
        bad = client.post("/sessions", json={"mode": "create", "recipe": "druid", "spell_id": 774})
        assert bad.status_code in (400, 422)


def test_chat_can_point_a_new_draft_at_a_catalog_spell():
    import json

    from aura_goblin import inference
    from aura_goblin.editing import TrackSpell
    from aura_goblin.workspace import Message

    state = Workspace.start(Start(mode="create"))
    prompt = json.loads(inference.context(state, "Show Blessing of Might on me please"))
    assert prompt["spells"] == [
        {"key": "paladin/Blessing of Might", "class": "PALADIN", "ranks": 7}
    ]
    state.ai_history = [Message(role="user", text="track my renew")]
    later = json.loads(inference.context(state, "yes, on my target"))
    assert later["spells"][0]["key"] == "priest/Renew"
    op = TrackSpell(
        op="track_spell", spell="paladin/Blessing of Might", unit="player", caster="any"
    )
    state.propose(Proposal(base_revision=0, operations=(op,)))
    assert state.empty and state.pending and "Blessing of Might" in state.pending.changes[0]
    icon = decode(state.apply(state.proposal))["d"]
    assert icon["id"] == "Blessing of Might" and icon["load"]["class_and_spec"]["single"] == 1486
    assert icon["width"] == 48 and icon["conditions"] == {}
    assert summarize(icon, None).spell == "Blessing of Might"


def test_track_spell_is_refused_outside_new_drafts():
    from aura_goblin.editing import TrackSpell
    from aura_goblin.recipes import RECIPES

    op = TrackSpell(op="track_spell", spell="warlock/Corruption", unit="target", caster="mine")
    state = Workspace.start(Start(mode="edit", paste=RECIPES["druid"]()))
    with pytest.raises(AuraError, check=lambda error: "new aura" in str(error).lower()):
        state.propose(Proposal(base_revision=0, operations=(op,)))


def test_optional_recipes_can_switch_spells_and_blank_drafts_accept_exact_ids():
    from aura_goblin.editing import TrackSpell
    from aura_goblin.spells import typed_ids

    for recipe in ("seal", "judgement", "moonfire"):
        draft = Workspace.start(Start(mode="create", recipe=recipe))
        op = TrackSpell(op="track_spell", spell="warlock/Corruption", unit="target", caster="mine")
        draft.propose(Proposal(base_revision=0, operations=(op,)))
        icon = decode(draft.apply(draft.proposal))["d"]
        assert summarize(icon, None).spell == "Corruption"
        assert icon["width"] == 48 and icon["load"]["class_and_spec"]["single"] == 1490
    assert typed_ids("track trinket 1234321 please, 30s and 2.5") == [1234321]
    draft = Workspace.start(Start(mode="create"))
    op = TrackSpell(op="track_spell", spell="id/1234321", unit="player", caster="any")
    draft.propose(Proposal(base_revision=0, operations=(op,)))
    icon = decode(draft.apply(draft.proposal))["d"]
    assert summarize(icon, None).spell == "Spell 1234321" and icon["load"].get("class") is None
    with pytest.raises(AuraError):
        TrackSpell(op="track_spell", spell="id/0012", unit="player", caster="any") and draft.apply(
            Proposal(
                base_revision=0,
                operations=(
                    TrackSpell(op="track_spell", spell="id/0012", unit="player", caster="any"),
                ),
            )
        )
