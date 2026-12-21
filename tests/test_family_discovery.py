"""Exercise the model's scoped schema and the exported native filters together."""

import asyncio
import json
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from aura_goblin import gamedata
from aura_goblin import inference as ai
from aura_goblin.api import create_app
from aura_goblin.codec import decode
from aura_goblin.compatibility import PACK
from aura_goblin.design import Aura
from aura_goblin.editing import trigger_of
from aura_goblin.serialization import AuraError
from aura_goblin.workspace import Decision, Start, Workspace

FAMILIES = ["druid/Rejuvenation", "druid/Regrowth"]
EFFECTS = ["Judgement of Wisdom", "Judgement of Light"]
BUFF = dict(type="aura", caster="mine", unit="player", aura_type="buff")
DEBUFF = dict(type="aura", caster="mine", unit="target", aura_type="debuff")


def test_family_lookup_binds_the_whole_list_to_this_turn():
    agent = ai.DeepSeek("offline")
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, "A single buff icon for any of my Seals plus a potion timer.")
    assert not json.loads(prompt)["spells"]
    families = list(PACK.templates["seal"].families)

    def model(messages, info):
        (output,) = info.output_tools
        definitions = output.parameters_json_schema["$defs"]
        if info.function_tools:
            assert "Aura" not in definitions
            call = ToolCallPart(
                "search_game",
                {
                    "queries": [
                        {"use": "aura_family", "query": "Seals"},
                        {"use": "item_cooldown", "query": "major health potion"},
                    ]
                },
            )
        else:
            schema = definitions["Aura"]
            assert schema["oneOf"] == [{"required": ["spell"]}, {"required": ["spells"]}]
            alternatives = schema["properties"]["spells"]
            assert alternatives["uniqueItems"] and set(alternatives["items"]["enum"]) == set(
                families
            )
            assert 13446 in definitions["ItemId"]["enum"]
            proposal = dict(
                type="create",
                group_name="Preparation",
                icons=[
                    BUFF | dict(display_name="Seals", spells=families),
                    dict(
                        type="cooldown",
                        display_name="Potion",
                        source=dict(type="item", item_id=13446),
                        show="always",
                    ),
                ],
            )
            call = ToolCallPart(
                output.name,
                {
                    "result": dict(
                        kind="propose", unmet_request=None, base_revision=0, design=proposal
                    )
                },
            )
        return ModelResponse(parts=[call])

    with agent.agent.override(model=FunctionModel(model)):
        result = asyncio.run(agent.respond(prompt))
    # Even if all but one source were granted, the entire HUD must be rejected.
    with pytest.raises(AuraError, match="offered"):
        ai.handle_reply(
            state,
            prompt,
            result.reply,
            tuple(
                h for h in result.hits if not isinstance(h, ai.FamilyMatch) or h.key != families[-1]
            ),
        )
    assert not state.pending and state.empty
    ai.handle_reply(state, prompt, result.reply, result.hits)
    state.decide(Decision(base_revision=0, proposal_id=state.pending.id, accept=True))
    first, second = decode(state.export_paste())["c"].values()
    assert len(trigger_of(first)["auraRankSpellIDs"]) == 7
    assert trigger_of(second)["itemName"] == 13446


@pytest.mark.parametrize(
    "selection",
    [
        dict(spells=[]),
        dict(spells=FAMILIES[:1]),
        dict(spells=FAMILIES * 2),
        dict(spell=FAMILIES[0], spells=FAMILIES),
        dict(spells=["id/774", FAMILIES[0]]),
        dict(spells=["paladin/Judgement", FAMILIES[0]]),
        dict(spells=FAMILIES, effect=EFFECTS),
    ],
)
def test_malformed_or_mixed_selections_are_rejected(selection):
    with pytest.raises(ValidationError):
        Aura.model_validate(BUFF | selection)


def test_picker_and_reimport_preserve_multiple_native_filters(tmp_path):
    with TestClient(create_app(tmp_path / "sessions.db")) as client:
        draft = client.post("/sessions", json={"mode": "create"}).json()
        url = "/sessions/" + draft["id"]
        design = dict(
            type="create",
            icons=[
                BUFF | dict(spells=FAMILIES),
                DEBUFF | dict(spell="paladin/Judgement", effect=EFFECTS),
            ],
        )
        review = client.post(
            url + "/customize",
            json=dict(
                base_revision=0,
                catalogue_id=draft["catalogue_id"],
                design=design,
            ),
        )
        assert review.status_code == 200, review.text
        pending = review.json()["pending"]
        result = client.post(
            url + "/decisions", json=dict(base_revision=0, proposal_id=pending["id"], accept=True)
        )
        assert result.status_code == 200
        paste = client.post(url + "/export", json={"base_revision": 1}).json()["paste"]
        restored = Workspace.start(Start(mode="edit", paste=paste))
        assert restored.summary("node_2").spells == tuple(FAMILIES)
        assert "same-name variants" in restored.summary("node_2").description
        assert restored.summary("node_3").effect == tuple(EFFECTS)
        first, second = decode(paste)["c"].values()
        assert trigger_of(first)["auraRankSpellIDs"] == {1: "774", 2: "8936"}
        assert list(trigger_of(second)["auraRankSpellIDs"].values()) == EFFECTS


def test_named_lookup_offers_families_and_separate_exact_ids(monkeypatch):
    name = "Power Word: Fortitude"
    key = "priest/" + name
    ids = (1243, 1244, 1245, 2791, 10937, 10938)
    index = gamedata.Index("spell", {"a": (name, [*ids, 10939, 10940])})
    db = gamedata.GameData("synthetic", "fixture", gamedata.Index("item", {}), index)
    monkeypatch.setattr(gamedata, "current", lambda: db)
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, "A buff for Power Word:Fortitde on me")
    assert not json.loads(prompt)["spells"]
    scope = ai.TurnScope(prompt)
    results = ai.search_game(
        SimpleNamespace(deps=scope, run_step=1),
        [ai.SpellQuery(use="aura", query=name)],
    )["matches"]
    assert results[0]["spell"] == key and results[0]["ranks"] == 6
    assert results[1]["spell"] == "id/1243"
    assert ai._spell_matches("1243") == (index.ids[1243],)
    assert ai._spell_matches("Power Word: Fortitde")[0] == ai.FamilyMatch(key)
    reply = ai.Propose.model_validate(
        dict(
            base_revision=0,
            design=dict(
                type="create", icons=[dict(type="aura", spell=key, unit="player", aura_type="buff")]
            ),
        )
    )
    with pytest.raises(AuraError, match="offered"):
        ai.handle_reply(state, prompt, reply, scope.hits[1:])
    ai.handle_reply(state, prompt, reply, scope.hits)
    state.decide(Decision(base_revision=0, proposal_id=state.pending.id, accept=True))
    trigger = trigger_of(decode(state.export_paste())["d"])
    assert list(trigger["auraspellids"].values()) == list(map(str, ids))
    assert state.summary().caster == "Any caster"


def test_edit_uses_existing_single_rank_evidence_and_allows_own_casts():
    state = Workspace.start(Start(mode="create", recipe="spell", spell_id=1243, caster="mine"))
    state = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    prompt = ai.context(state, "Track its other ranks too.")
    data = json.loads(prompt)
    assert not data["spells"]
    assert data["capabilities"]["rank_alternative"]["ranks"] == 6
    assert "duration_alternative" not in data["capabilities"]
    key = "priest/Power Word: Fortitude"
    agent = ai.DeepSeek("offline")

    def model(messages, info):
        tool = info.output_tools[0]
        defs = tool.parameters_json_schema["$defs"]
        assert defs["Edit"]["properties"]["spell"]["enum"] == [key]
        assert "Create" not in defs
        change = dict(type="edit", target="root", spell=key)
        reply = dict(kind="propose", unmet_request=None, base_revision=0, design=change)
        return ModelResponse(parts=[ToolCallPart(tool.name, dict(result=reply))])

    with agent.agent.override(model=FunctionModel(model)):
        result = asyncio.run(agent.respond(prompt))
    ai.handle_reply(state, prompt, result.reply)
    state.decide(Decision(base_revision=0, proposal_id=state.pending.id, accept=True))
    assert state.summary().caster == "Mine only"
    assert state.summary().rank_option is None
    assert len(trigger_of(decode(state.export_paste())["d"])["auraspellids"]) == 6


def test_missing_node_separator_is_only_resolved_for_offered_model_targets():
    state = Workspace.start(Start(mode="create"))
    icons = [BUFF | dict(spell=FAMILIES[0]) for _ in range(5)]
    create = ai.Propose.model_validate(
        dict(base_revision=0, design=dict(type="create", icons=icons))
    )
    ai.handle_reply(state, ai.context(state, "Rejuvenation"), create)
    state.decide(Decision(base_revision=0, proposal_id=state.pending.id, accept=True))
    prompt = ai.context(state, "Resize the final member")
    agent = ai.DeepSeek("offline")
    change = dict(type="edit", target="node6", size=dict(width=36, height=36))
    reply = dict(
        kind="propose",
        unmet_request=None,
        base_revision=1,
        design=dict(type="revise", edits=[change]),
    )
    with pytest.raises(ValidationError):
        ai.Propose.model_validate(reply)

    def model(messages, info):
        tool = info.output_tools[0]
        spec = tool.parameters_json_schema["$defs"]["Edit"]
        assert "node_6" in spec["properties"]["target"]["enum"]
        return ModelResponse(parts=[ToolCallPart(tool.name, dict(result=reply))])

    with agent.agent.override(model=FunctionModel(model)):
        result = asyncio.run(agent.respond(prompt))
    ai.handle_reply(state, prompt, result.reply)
    assert state.proposal.member_targets == ("node_6",)
    context = ai._validation_context(SimpleNamespace(deps=ai.TurnScope(prompt)))
    for bad in ("node7", "node06", "Node6", "6", "node 6"):
        with pytest.raises(ValidationError):
            ai.Edit.model_validate(change | {"target": bad}, context=context)


def test_row_cannot_silently_discard_grid_alignment():
    with pytest.raises(ValidationError, match="Only grids"):
        ai.Propose.model_validate(
            dict(
                base_revision=0,
                design=dict(type="arrange", layout=dict(direction="row", alignment="center")),
            )
        )
