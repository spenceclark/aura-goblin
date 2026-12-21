"""Synthetic consumable HUD revisions, including the item and spell name collision."""

import asyncio
import json
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from aura_goblin import inference as ai
from aura_goblin.api import create_app
from aura_goblin.codec import decode
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Navigate, Start, Workspace, summarize

ORIGINAL = [13446, 13444, 14530]
UPDATED = [3928, 6149, 8545]
STONE = 5509
INITIAL = "One always-visible row of cooldown icons with bag quantities for Major Healing Potion, Major Mana Potion and Heavy Runecloth Bandage."
CHANGE = "Switch those to superior health potion, greater mana potion and heavy mageweave bandage in order. Add a Healthstone in fourth place."
APPEND = "Leave all three as they are and put a Healthstone after them."


def source(number):
    return dict(type="item", item_id=number)


def timer(number):
    return dict(type="cooldown", source=source(number), show="always", inventory_count=number)


def revise(ids=UPDATED):
    return dict(
        type="revise",
        edits=[
            dict(type="edit", target=f"node_{i}", source=source(n)) for i, n in enumerate(ids, 2)
        ],
        add=[timer(STONE)],
    )


def propose(state, text, design):
    reply = ai.Propose.model_validate(dict(base_revision=state.revision, design=design))
    ai.handle_reply(state, ai.context(state, text), reply, lookup() if text == CHANGE else ())


def lookup():
    return ai.gamedata.current().search("item", ["Superior Healing Potion"])


def accept(state):
    assert state.pending
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def initial():
    state = Workspace.start(Start(mode="create"))
    propose(state, INITIAL, dict(type="create", icons=[timer(n) for n in ORIGINAL]))
    accept(state)
    return state


def verify(doc, ids):
    assert doc["d"]["regionType"] == "group" and len(doc["c"]) == len(ids)
    for i, number in enumerate(ids, 1):
        row = doc["c"][i]
        summary = summarize(row, None)
        assert summary.source and summary.source.model_dump() == source(number)
        assert summary.inventory_count == number and summary.show == "always"
        assert summary.activation is None and summary.display is None
        assert (summary.x, summary.y, summary.width, summary.height) == ((i - 1) * 52, 0, 48, 48)
        assert row["triggers"][1]["trigger"]["itemName"] == number
        assert row["subRegions"][2]["text_text"] == "%2.stacks"


@pytest.mark.parametrize("prefix, ids", [("", UPDATED), ("major-", ORIGINAL)])
def test_four_item_imports(prefix, ids):
    path = Path(__file__).parents[1] / "examples" / f"m2-{prefix}consumables.txt"
    verify(decode(path.read_text().strip()), ids + [STONE])


def test_potion_swap_and_player_class_in_one_revision(pytestconfig):
    state = initial()
    before = state.export_paste()
    request = 'Use "Superior Healing Potion" and "Greater Mana Potion" and only enable this HUD for Paladins.'
    prompt = ai.context(state, request)
    if pytestconfig.getoption("--m1-live"):
        agent = ai.configured()
        assert agent
        result = asyncio.run(agent.respond(prompt))
        reply, hits = result.reply, result.hits
    else:
        changes = revise(UPDATED[:2])["edits"] + [dict(type="edit", target="node_4")]
        design = dict(
            type="revise", edits=[{**edit, "load": {"class": "PALADIN"}} for edit in changes]
        )
        reply = ai.Propose.model_validate(dict(base_revision=state.revision, design=design))
        hits = ()
    assert isinstance(reply, ai.Propose), reply
    ai.handle_reply(state, prompt, reply, hits)
    assert state.pending and state.export_paste() == before
    assert "PALADIN" in " ".join(state.pending.changes)
    saved = accept(state)
    verify(saved, [*UPDATED[:2], ORIGINAL[2]])
    for i, row in saved["c"].items():
        assert row["uid"] == decode(before)["c"][i]["uid"]
        assert row["load"] == {
            "use_class_and_spec": True,
            "class_and_spec": {"single": 1486, "multi": {}},
        }
    reopened = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    reopened.select("node_2")
    context = json.loads(ai.context(reopened, "Which classes can use this?"))
    for member in [context["icon"], *context["group"][1:]]:
        assert member["load"] == {"class": "PALADIN"}
    state.navigate(Navigate(base_revision=state.revision, direction="undo"))
    assert state.export_paste() == before


def test_whole_item_names_and_explicit_spells_remain_distinct():
    state = initial()
    data = json.loads(ai.context(state, APPEND))
    assert data["exact_item_matches"] == {"Healthstone": STONE}
    assert not data["spells"]
    assert not json.loads(ai.context(state, CHANGE))["spells"]
    assert "item" in data["capabilities"]["tracking"]["cooldown"]["sources"]
    assert all("spell" not in member for member in data["group"])
    spell = "warlock/Create Healthstone"
    aura = dict(type="aura", spell=spell, unit="player", caster="mine")
    with pytest.raises(AuraError):
        propose(state, APPEND, dict(type="extend", icons=[aura]))
    assert not state.pending
    data = json.loads(ai.context(state, "Create Healthstone"))
    assert data["spells"][0]["key"] == spell and "exact_item_matches" not in data
    data = json.loads(ai.context(state, "Greater Healthstone, HEAVY Mageweave Bandage, Renew"))
    assert data["exact_item_matches"] == {
        "Greater Healthstone": 5510,
        "Heavy Mageweave Bandage": 8545,
    }
    assert any(entry["key"] == "priest/Renew" for entry in data["spells"])


@pytest.mark.parametrize("manual", [True, False])
def test_api_review_and_undo_source_changes(tmp_path, monkeypatch, manual):
    class Assistant:
        async def respond(self, prompt):
            return ai.Result(
                ai.Propose.model_validate(dict(base_revision=0, design=revise())),
                500,
                Decimal("0.0001"),
                hits=lookup(),
            )

    monkeypatch.setattr(ai, "configured", lambda: Assistant())
    before = initial().export_paste()
    with TestClient(create_app(tmp_path / "edit.db")) as client:
        sid = client.post("/sessions", json=dict(mode="edit", paste=before)).json()["id"]
        url = "/sessions/" + sid

        def post(endpoint, revision, **data):
            response = client.post(url + endpoint, json=dict(base_revision=revision, **data))
            assert response.status_code == 200, response.text
            return response.json()

        if manual:
            review = post(
                "/customize", 0, catalogue_id=ai.catalogue.ID, design=revise()["edits"][0]
            )
            ids = [UPDATED[0], *ORIGINAL[1:]]
        else:
            review = post("/turns", 0, assisted=True, text=CHANGE, turn_id="switch")
            ids = UPDATED + [STONE]
        assert post("/export", 0)["paste"] == before
        post("/decisions", 0, proposal_id=review["pending"]["id"], accept=True)
        verify(decode(post("/export", 1)["paste"]), ids)
        post("/history", 1, direction="undo")
        assert post("/export", 2)["paste"] == before


@pytest.mark.parametrize("imported", [True, False])
def test_revise_one_review_with_undo_redo_and_reload(imported):
    state = initial()
    before = state.export_paste()
    if imported:
        state = Workspace.start(Start(mode="edit", paste=before))
    state.select("node_3")
    propose(state, CHANGE, revise())
    assert before == state.export_paste()
    state = Workspace.model_validate_json(state.model_dump_json())
    changes = " ".join(state.pending.changes)
    for name in [
        "Superior Healing Potion",
        "Greater Mana Potion",
        "Heavy Mageweave Bandage",
        "Healthstone",
    ]:
        assert name in changes
    result = accept(state)
    updated = state.export_paste()
    verify(result, UPDATED + [STONE])
    old = decode(before)
    assert equal(old["d"], {**result["d"], "id": old["d"]["id"]}) and state.selected == "node_3"
    if imported:
        assert old["d"]["id"] == result["d"]["id"]
    else:
        assert "Superior Healing Potion" in result["d"]["id"]
    updated_names = ["Superior Healing Potion", "Greater Mana Potion", "Heavy Mageweave Bandage"]
    for i in range(1, 4):
        assert old["c"][i]["uid"] == result["c"][i]["uid"]
        expected = old["c"][i]["id"] if imported else updated_names[i - 1]
        assert result["c"][i]["id"] == expected
    state.navigate(Navigate(direction="undo", base_revision=state.revision))
    assert state.export_paste() == before
    assert "Major Healing Potion" in " ".join(state.latest)
    state.navigate(Navigate(direction="redo", base_revision=state.revision))
    assert state.export_paste() == updated
    reopened = Workspace.start(Start(mode="edit", paste=updated))
    assert reopened.summary("node_2").source.item_id == 3928


@pytest.mark.parametrize(
    "fault",
    ["unknown_item", "bad_member", "root", "duplicate", "invalid_setting", "unoffered_addition"],
)
def test_invalid_member_or_addition_cannot_change_any_existing_member(fault):
    state = initial()
    before = state.export_paste()
    design = revise()
    last = design["edits"][-1]
    if fault == "unknown_item":
        last["source"] = source(889977)
    elif fault == "bad_member":
        last["target"] = "node_12"
    elif fault == "root":
        last["target"] = "node_1"
    elif fault == "duplicate":
        last["target"] = "node_2"
    elif fault == "invalid_setting":
        last["glow_below"] = 3
    else:
        design["add"] = [timer(889977)]
    with pytest.raises((AuraError, ValidationError)):
        propose(state, CHANGE, design)
    assert before == state.export_paste() and not state.pending


def test_revise_non_item_settings_without_appending():
    state = initial()
    propose(
        state,
        "Change the size of the two potion icons to 45",
        dict(
            type="revise",
            edits=[
                dict(type="edit", target=key, size=dict(width=45, height=45))
                for key in ["node_2", "node_3"]
            ],
        ),
    )
    result = accept(state)
    assert [r["width"] for r in result["c"].values()] == [45, 45, 48]


@pytest.mark.parametrize("replace", [True, False])
def test_consumable_followup(pytestconfig, replace):
    state = initial()
    before = state.export_paste()
    request = CHANGE if replace else APPEND
    prompt = ai.context(state, request)
    if pytestconfig.getoption("--m1-live"):
        agent = ai.configured()
        assert agent
        result = asyncio.run(agent.respond(prompt))
        assert result.cost is not None and result.requests <= 2
        reply = result.reply
        hits = result.hits
    else:
        design = revise() if replace else dict(type="extend", icons=[timer(STONE)])
        reply = ai.Propose.model_validate(dict(base_revision=1, design=design))
        hits = lookup() if replace else ()
    assert isinstance(reply, ai.Propose), reply
    ai.handle_reply(state, prompt, reply, hits)
    assert state.pending and state.export_paste() == before
    result = accept(state)
    verify(result, (UPDATED if replace else ORIGINAL) + [STONE])
    if replace:
        initial_rows = decode(before)["c"]
        for i in range(1, 4):
            assert result["c"][i]["uid"] == initial_rows[i]["uid"]
            assert result["c"][i]["id"] != initial_rows[i]["id"]
    if not replace:
        for i in range(1, 4):
            assert equal(result["c"][i], decode(before)["c"][i])
