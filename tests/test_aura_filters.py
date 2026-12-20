"""The native aura filter and selected unit are independent, including in HUDs."""

import asyncio
import json
from dataclasses import replace

import pytest

from aura_goblin import gamedata
from aura_goblin import inference as ai
from aura_goblin.codec import decode, encode
from aura_goblin.design import Create, compile_design
from aura_goblin.serialization import AuraError
from aura_goblin.workspace import Decision, Navigate, Start, Workspace


def aura(unit="player", aura_type="debuff", number=25771, **settings):
    return dict(
        type="aura", spell=f"id/{number}", unit=unit, aura_type=aura_type, caster="any", **settings
    )


def create(state, *icons):
    proposal = ai.Propose.model_validate(
        dict(base_revision=0, design=dict(type="create", icons=list(icons)))
    )
    ai.handle_reply(state, ai.context(state, "Use spell IDs 25771 and 8733"), proposal)


def accept(state):
    assert state.pending
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


@pytest.mark.parametrize("unit", ["target", "player"])
@pytest.mark.parametrize(
    "aura_type,number,expected", [("debuff", 25771, "HARMFUL"), ("buff", 8733, "HELPFUL")]
)
def test_filter_round_trip_and_followup(unit, aura_type, number, expected):
    state = Workspace.start(Start(mode="create"))
    create(state, aura(unit, aura_type, number))
    if unit == "player" and aura_type == "debuff":
        assert "even outside combat" in " ".join(state.pending.changes)
        assert "Total Duration = 60s" in " ".join(state.pending.changes)
    else:
        assert "NeverSecret" not in " ".join(state.pending.changes)
    row = accept(state)["d"]
    trigger = row["triggers"][1]["trigger"]
    assert (trigger["unit"], trigger["debuffType"]) == (unit, expected)
    assert "nativeFilters" not in trigger
    reopened = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    assert json.loads(ai.context(reopened, "make it bigger"))["icon"]["aura_type"] == aura_type
    change = ai.Propose(
        base_revision=0, design=dict(type="edit", target="root", size=dict(width=64, height=64))
    )
    ai.handle_reply(reopened, ai.context(reopened, "make it bigger"), change)
    assert accept(reopened)["d"]["triggers"] == row["triggers"]


@pytest.mark.parametrize(
    "settings", [{"visibility": "missing"}, {"visibility": "always"}, {"load": {"combat": True}}]
)
def test_player_debuff_cannot_offer_unreliable_filter(settings):
    state = Workspace.start(Start(mode="create"))
    with pytest.raises(AuraError):
        create(state, aura(**settings))
    assert not state.pending and state.empty


def bandage_hud():
    """Synthetic re-import after adding a second exact ID in ForeverAuras."""
    items = [
        dict(type="cooldown", source=dict(type="item", item_id=i), show="always")
        for i in (3928, 6149, 8545, 5509)
    ]
    state = Workspace.start(Start(mode="create"))
    design = Create.model_validate(dict(type="create", icons=[*items, aura(number=11196)]))
    state.propose(compile_design(design, 0, {"id/11196"}))
    doc = accept(state)
    row = doc["c"][5]
    trigger = {**row["triggers"][1]["trigger"], "auraspellids": {1: "11196", 2: "1305047"}}
    triggers = {**row["triggers"], 1: {"trigger": trigger, "untrigger": {}}}
    paste = encode({**doc, "c": {**doc["c"], 5: {**row, "triggers": triggers}}})
    reopened = Workspace.start(Start(mode="edit", paste=paste))
    reopened.select("node_6")
    return reopened


def test_bandage_diagnosis_distinguishes_load_visibility_and_client_filter():
    state = bandage_hud()
    original = state.export_paste()
    data = json.loads(
        ai.context(state, "My Recently Bandaged debuff is active outside combat but invisible.")
    )
    icon = data["icon"]
    assert icon["spell"] == "Recently Bandaged (spells 11196, 1305047)"
    assert icon["spell_ids"] == [11196, 1305047] and icon["caster"] == "any"
    assert icon["base_duration_seconds_by_id"] == {"11196": 60, "1305047": "indefinite"}
    assert data["capabilities"]["duration_alternative"]["match_by_duration"] == {
        "operator": "=",
        "seconds": 60,
    }
    assert not icon["never_load"] and icon["load"] == {}
    assert icon["visibility"] == "active" and icon["unit"] == "player"
    client = data["capabilities"]["client"]
    assert (
        "even outside combat" in client["player_debuff"]
        and "NeverSecret" in client["player_debuff"]
    )
    assert icon["aura_secrecy_flag"] == "unmarked"
    assert client["runtime_secrecy"] == "unknown offline"
    assert data["capabilities"]["player_debuff_filters"]["supported"] == [
        "spell_ids",
        "match_by_duration",
        "aura_filters",
    ]
    assert "visibility" not in data["capabilities"]["selected_fields"]
    assert "match_by_duration" in data["capabilities"]["selected_fields"]
    assert state.export_paste() == original


def test_explicit_never_secret_keeps_identity_without_a_duration_warning(monkeypatch):
    spells = gamedata.current().spells
    hit = replace(spells.ids[25771], aura_secrecy_flag="NeverSecret")
    monkeypatch.setitem(spells.ids, hit.id, hit)
    state = Workspace.start(Start(mode="create"))
    supplied = json.loads(ai.context(state, "Track spell 25771 on me"))
    assert supplied["spells"][0]["aura_secrecy_flag"] == "NeverSecret"
    create(state, aura())
    assert "Total Duration" not in " ".join(state.pending.changes)
    assert accept(state)["d"]["triggers"][1]["trigger"]["auraspellids"] == {1: "25771"}
    assert "NeverSecret" in state.summary().description
    assert "even outside combat" not in state.summary().description
    data = json.loads(ai.context(state, "How is it filtered?"))
    assert data["icon"]["aura_secrecy_flag"] == "NeverSecret"
    assert "duration_alternative" not in data["capabilities"]


def test_no_change_cannot_be_offered_as_a_filter_fix():
    state = bandage_hud()
    question = ai.Ask.model_validate(
        dict(
            question="Which change?",
            choices=[
                dict(
                    label="Drop the ID filter",
                    design=dict(type="edit", target="node_6", caster="any"),
                ),
                dict(
                    label="My casts only", design=dict(type="edit", target="node_6", caster="mine")
                ),
            ],
        )
    )
    ai.handle_reply(state, ai.context(state, "Why is this hidden?"), question)
    assert [choice.label for choice in state.choices] == ["My casts only"]
    assert not state.pending and state.revision == 0


def test_duration_workaround_changes_only_selected_filter_and_undo_restores_both_ids():
    state = bandage_hud()
    original = state.export_paste()
    doc = decode(original)
    total = {"operator": "=", "seconds": 60}
    change = ai.Propose.model_validate(
        dict(base_revision=0, design=dict(type="edit", target="node_6", match_by_duration=total))
    )
    ai.handle_reply(state, ai.context(state, "Use the 60-second alternative"), change)
    review = " ".join(state.pending.changes)
    assert "Removed the spell ID filter" in review and "Approximate match" in review
    assert state.export_paste() == original
    result = accept(state)
    row = doc["c"][5]
    entry = row["triggers"][1]
    expected = {
        **entry["trigger"],
        "secretUseSpellIDs": False,
        "useExactSpellId": True,
        "auraspellids": {},
        "secretUseTotal": True,
        "secretTotalOperator": "=",
        "secretTotal": "60",
    }
    triggers = {**row["triggers"], 1: {**entry, "trigger": expected}}
    assert result == {**doc, "c": {**doc["c"], 5: {**row, "triggers": triggers}}}
    state.navigate(Navigate(base_revision=1, direction="undo"))
    assert state.export_paste() == original
    state.navigate(Navigate(base_revision=2, direction="redo"))
    reopened = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    reopened.select("node_6")
    ctx = json.loads(ai.context(reopened, "What is selected?"))
    assert ctx["icon"]["match_by_duration"] == ctx["group"][-1]["match_by_duration"] == total
    assert "spell_ids" not in ctx["icon"] and "client" not in ctx["capabilities"]
    assert "NeverSecret" not in reopened.summary().description


def test_live_bandage_diagnosis_preserves_existing_hud(pytestconfig):
    if not pytestconfig.getoption("--m1-live"):
        pytest.skip("Opt in with --m1-live")
    state = bandage_hud()
    original = state.export_paste()
    agent = ai.configured()
    assert agent

    async def replay():
        for text in (
            "Why isn't my Recently Bandaged icon showing?",
            "The debuff is active on me and I am out of combat. The icon is still invisible.",
        ):
            prompt = ai.context(state, text)
            response = await agent.respond(prompt)
            assert isinstance(response.reply, ai.Explain | ai.Ask)
            ai.handle_reply(state, prompt, response.reply, response.hits)
            assert not state.pending and state.export_paste() == original
        # The offline test checks the exact client rule. The player can get a
        # plain-language explanation without the internal classification name.
        assert any("filter" in m.text.lower() for m in state.messages if m.role == "assistant")
        prompt = ai.context(
            state,
            "The unfiltered copy works when the original doesn't. Suggest a workaround for just this icon.",
        )
        response = await agent.respond(prompt)
        ai.handle_reply(state, prompt, response.reply, response.hits)
        # A reviewable edit or a suggested compromise can both supply the value.
        assert state.export_paste() == original
        if not state.pending:
            assert "60" in state.messages[-1].text or any("60" in c.label for c in state.choices)
            prompt = ai.context(state, "Yes, use that approximation for the selected icon only.")
            response = await agent.respond(prompt)
            ai.handle_reply(state, prompt, response.reply, response.hits)
        assert state.pending and "Approximate match" in " ".join(state.pending.changes)
        updated = accept(state)
        assert all(updated["c"][i] == decode(original)["c"][i] for i in range(1, 5))
        trigger = updated["c"][5]["triggers"][1]["trigger"]
        assert trigger["secretTotal"] == "60" and trigger["secretTotalOperator"] == "="
        assert not trigger["secretUseSpellIDs"] and not trigger["auraspellids"]

    asyncio.run(replay())


def test_positive_debuff_attribute_blocks_buff_even_on_an_older_design():
    if not gamedata.current().spells.ids[25771].debuff:
        pytest.skip("This unenhanced FrameCraft snapshot lacks SpellMisc")
    state = Workspace.start(Start(mode="create"))
    with pytest.raises(AuraError, match="debuff"):
        create(state, aura(aura_type="buff"))
    old = aura()
    del old["aura_type"]
    create(state, old)
    assert accept(state)["d"]["triggers"][1]["trigger"]["debuffType"] == "HARMFUL"


def test_live_first_turn_offers_player_debuff_duration_without_failure_report(pytestconfig):
    if not pytestconfig.getoption("--m1-live"):
        pytest.skip("Opt in with --m1-live")
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, "Show Recently Bandaged on me while it is active, from any caster.")
    agent = ai.configured()
    assert agent is not None
    result = asyncio.run(agent.respond(prompt))
    assert isinstance(result.reply, ai.Ask), result.reply
    ai.handle_reply(state, prompt, result.reply, result.hits)
    assert not state.pending and state.empty
    assert any(c.design.icons[0].type == "aura" for c in result.reply.choices)
    choice = next(
        (c for c in result.reply.choices if c.design.icons[0].type == "duration_aura"), None
    )
    assert choice, result.reply
    state.propose(next(c.proposal for c in state.choices if c.label == choice.label))
    assert "Approximate match" in " ".join(state.pending.changes)
    trigger = accept(state)["d"]["triggers"][1]["trigger"]
    assert trigger["unit"] == "player" and trigger["debuffType"] == "HARMFUL"
    assert trigger["secretTotal"] == "60" and trigger["secretTotalOperator"] == "="
    assert not trigger["secretUseSpellIDs"] and not trigger["auraspellids"]


def test_search_defaults_and_spelling_candidates():
    db = gamedata.current()
    for term in ["Superior Health Potion", "superior heling potion", "Superior Healing Potions"]:
        hits = db.search("item", [term], item_variants=False)
        assert hits[0].id == 3928 and all(h.id != 288896 for h in hits)
    assert [h.id for h in db.search("item", ["healthstone"], item_variants=False)] == [5509]
    assert [h.id for h in db.search("item", ["healthstone"], item_variants=True)] == [
        5509,
        19008,
        19009,
    ]
    assert db.search("item", ["19009"], item_variants=False)[0].id == 19009
    assert db.search("spell", ["forbearence"])[0].id == 25771


@pytest.mark.parametrize(
    "text,expected",
    [
        (
            "Show an always visible cooldown icon for my whipper root tubers with the number in my bags.",
            [("item", 11951)],
        ),
        (
            "Show an icon while I have the Forbearance debuff, whoever applied it.",
            [("debuff", 25771)],
        ),
        (
            "Make a row of two icons. First a cooldown for my dark runes with the bag count, always visible. Second, show Forbearance on me while it is active from any caster.",
            [("item", 20520), ("debuff", 25771)],
        ),
        ("Show my Mighty Rage buff while it is active on me, from any caster.", [("buff", 17528)]),
    ],
    ids=["consumable", "player-debuff", "mixed", "player-buff"],
)
def test_live_client_search_then_export(pytestconfig, text, expected):
    if not pytestconfig.getoption("--m1-live"):
        pytest.skip("Opt in with --m1-live")
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, text)
    agent = ai.configured()
    assert agent is not None
    response = asyncio.run(agent.respond(prompt))
    assert response.requests == 2 and response.cost is not None
    for kind, number in expected:
        assert str(number) not in prompt
        namespace = "item" if kind == "item" else "spell"
        assert (namespace, number) in {(hit.kind, hit.id) for hit in response.hits}
    if len(expected) > 1:
        assert not any(h.kind == "spell" and h.name == "Dark Rune" for h in response.hits)
    print("search_game", [(hit.kind, hit.id) for hit in response.hits], response.cost)
    ai.handle_reply(state, prompt, response.reply, response.hits)
    if ("debuff", 25771) in expected:
        assert isinstance(response.reply, ai.Ask), response.reply
        assert any(c.design.icons[-1].type == "duration_aura" for c in response.reply.choices)
        exact = next(c for c in response.reply.choices if c.design.icons[-1].type == "aura")
        state.propose(next(c.proposal for c in state.choices if c.label == exact.label))
    else:
        assert isinstance(response.reply, ai.Propose), response.reply
    doc = accept(state)
    rows = [doc["c"][i] for i in sorted(doc["c"])] if doc.get("c") else [doc["d"]]
    for row, (kind, number) in zip(rows, expected, strict=True):
        trigger = row["triggers"][1]["trigger"]
        if kind == "item":
            assert trigger.get("itemName") == number, response.reply
            assert row["triggers"][2]["trigger"]["itemName"] == number
            assert trigger["genericShowOn"] == "showAlways"
        else:
            assert trigger["unit"] == "player" and "nativeFilters" not in trigger
            assert trigger["debuffType"] == ("HARMFUL" if kind == "debuff" else "HELPFUL")
            assert trigger["auraspellids"] == {1: str(number)}
            assert trigger["secretShowOn"] == "showOnActive"
