"""Compare bounded local evidence without widening a turn's approved tracking sources."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel

from aura_goblin import aura_comparison, catalogue, gamedata
from aura_goblin import inference as ai
from aura_goblin.duration import TotalDuration
from aura_goblin.serialization import AuraError
from aura_goblin.workspace import Start, Workspace


@pytest.fixture
def spells():
    return gamedata.Index(
        "spell",
        {
            "wanted": ("Wanted", [1, 2]),
            "curse": ("Curse effect", [3, 4]),
            "other": ("Other", [5, 6, 7, 8]),
            "uncertain": ("Uncertain", [9, 10]),
            "possible": ("Possible buff", [11]),
        },
        debuffs=frozenset(range(1, 11)),
        durations={
            1: 60000,
            2: "indefinite",
            3: 59500,
            4: 60500,
            5: 59499,
            6: 60501,
            7: 60050,
            8: 60051,
            9: "variable",
            11: 60000,
        },
        dispels={3: "Curse", 4: "Curse", 7: "none", 11: "Enrage"},
        flags={3: {"isBossAura": True}, 7: {"isBossAura": True}, 11: {"isStealable": False}},
    )


def test_name_or_id_excludes_target_and_counts_partial_evidence(spells):
    by_name = aura_comparison.lookup(spells, {}, "Wanted", None, None)
    assert by_name == aura_comparison.lookup(spells, {}, "1", None, None)
    assert by_name == aura_comparison.lookup(spells, {}, "id/1", None, None)
    assert "NeverSecret" in by_name["on_player"]
    assert by_name["target_ids_excluded_from_pool"] == 1
    assert by_name["other_candidate_ids"] == 4
    assert by_name["by_dispel_type"] == {"Curse": 2, "none": 1, "unknown": 1}
    assert by_name["by_flag"] == {"isBossAura": {"true": 2}}
    assert by_name["if_target_has_no_dispel_type"] == {
        "exclude_dispel_types": ["Curse"],
        "potential_ids_removed": 2,
        "requires_confirmation": True,
    }
    assert by_name["target_hints"] == {}
    typed = aura_comparison.lookup(spells, {}, "3", 60, "debuff")
    assert "if_target_has_no_dispel_type" not in typed
    assert typed["target_hints"] == {"dispel_type": "Curse", "aura_flags": {"isBossAura": True}}
    assert "unavailable" in aura_comparison.lookup(spells, {}, "Want", 60, "debuff")
    assert "unavailable" in aura_comparison.lookup(spells, {}, "Uncertain", None, "debuff")
    assert "unavailable" in aura_comparison.lookup(spells, {}, "Curse effect", None, "debuff")
    assert "unavailable" in aura_comparison.lookup(spells, {}, "1", None, "buff")
    assert "unavailable" in aura_comparison.lookup(spells, {}, "11", None, None)


@pytest.mark.parametrize("op,count", [("=", 5), ("<=", 4), (">=", 6)])
def test_duration_only_range_counts_and_unconfirmed_buffs(spells, op, count):
    icon = dict(
        type="duration_aura", aura_type="debuff", match_by_duration={"operator": op, "seconds": 60}
    )
    result = aura_comparison.lookup(spells, icon, None, None, None)
    assert result["other_candidate_ids"] == count
    assert result["target_unknown"]
    buffs = aura_comparison.lookup(spells, {}, None, 60, "buff")
    assert buffs["other_candidate_ids"] == 1 and "unclassified" in buffs["pool"]
    assert buffs["by_flag"] == {"isStealable": {"false": 1}}


def test_selected_filters_only_remove_known_conflicts_once(spells):
    icon = dict(
        type="aura",
        spell_ids=[1, 2],
        aura_type="debuff",
        aura_filters={"exclude_dispel_types": ["Curse"], "aura_flags": {"isBossAura": False}},
    )
    report = aura_comparison.lookup(spells, icon, None, None, None)
    assert report["conflicts_with_selected_properties"] == 3
    assert report["other_candidate_ids"] == 1 and report["by_dispel_type"] == {"unknown": 1}
    assert "if_target_has_no_dispel_type" not in report
    icon["aura_filters"] = {"include_dispel_types": ["Magic"]}
    report = aura_comparison.lookup(spells, icon, None, None, None)
    assert report["by_dispel_type"] == {"unknown": 1, "none": 1}


def test_bound_prefers_counts_over_long_examples():
    names = {str(i): ("界" * 159 + str(i), [i]) for i in range(1, 9)}
    db = gamedata.Index(
        "spell",
        names,
        frozenset(range(1, 9)),
        durations=dict.fromkeys(range(1, 9), 15000),
        dispels=dict(
            enumerate(("Enrage", "Poison", "Magic", "Bleed", "Disease", "Curse", "none"), 1)
        ),
    )
    report = aura_comparison.compare(db, TotalDuration(operator="=", seconds=15), "debuff")
    assert len(json.dumps(report).encode()) <= catalogue.MAX_LOOKUP
    assert len(report["by_dispel_type"]) == 8
    assert len(report["examples_by_dispel_type"]) < 8


def selected():
    return Workspace.start(Start(mode="create", recipe="spell", spell_id=11196, aura_type="debuff"))


def test_comparison_shares_reservation_and_checks_snapshot():
    prompt = ai.context(selected(), "Check competing auras")
    ctx = SimpleNamespace(deps=ai.TurnScope(prompt), run_step=1)
    report = ai.compare_auras(ctx)
    assert report["match_by_duration"]["seconds"] == 60
    assert ctx.deps.looked_up and not ctx.deps.hits
    with pytest.raises(AuraError):
        ai.search_game(ctx, [ai.SpellQuery(use="aura", query="Forbearance")])
    data = json.loads(prompt)
    data["capabilities"]["items"] = "stale"
    ctx.deps = ai.TurnScope(json.dumps(data))
    with pytest.raises(AuraError):
        ai.compare_auras(ctx)
    assert not ctx.deps.looked_up


def test_comparison_does_not_grant_competitors_or_change_display():
    state = selected()
    original = state.export_paste()
    agent = ai.DeepSeek("offline")
    prompt = ai.context(state, "What might this match?")

    def model(messages, info):
        (output,) = info.output_tools
        if info.function_tools:
            compare = next(t for t in info.function_tools if t.name == "compare_auras")
            part = ToolCallPart(compare.name, {})
        else:
            result = next(p.content for p in messages[-1].parts if isinstance(p, ToolReturnPart))
            assert result["other_candidate_ids"] >= 1
            assert "id/25771" not in json.dumps(output.parameters_json_schema)
            part = ToolCallPart(
                output.name, {"result": {"kind": "explain", "answer": "Other debuffs can match."}}
            )
        return ModelResponse(parts=[part])

    with agent.agent.override(model=FunctionModel(model)):
        response = asyncio.run(agent.respond(prompt))
    assert not response.hits and response.requests == 2
    ai.handle_reply(state, prompt, response.reply, response.hits)
    assert not state.pending and state.export_paste() == original


def test_live_competing_auras(pytestconfig, monkeypatch):
    if not pytestconfig.getoption("--m1-live"):
        pytest.skip("Opt in with --m1-live")
    state = selected()
    original = state.export_paste()
    reports = []
    lookup = aura_comparison.lookup

    def capture(*args):
        reports.append(lookup(*args))
        return reports[-1]

    monkeypatch.setattr(aura_comparison, "lookup", capture)
    agent = ai.configured()
    assert agent
    prompt = ai.context(
        state,
        "What other debuffs could match if I track this one by duration? Check the game data for competing auras and suggest how I might narrow it down. No edits yet.",
    )
    result = asyncio.run(agent.respond(prompt))
    assert len(reports) == 1 and reports[0]["other_candidate_ids"] > 0
    assert result.requests == 2 and not result.hits
    assert isinstance(result.reply, ai.Explain | ai.Ask)
    ai.handle_reply(state, prompt, result.reply, result.hits)
    assert not state.pending and state.export_paste() == original
    assert (
        "curse" in state.messages[-1].text.lower() and "disease" in state.messages[-1].text.lower()
    )
