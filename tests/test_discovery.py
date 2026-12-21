"""The same reviewed fields drive model proposals, local controls and decoded exports."""

import asyncio
import json
import sqlite3
from contextlib import closing
from decimal import Decimal
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage

from aura_goblin import catalogue
from aura_goblin import inference as ai
from aura_goblin.api import create_app
from aura_goblin.codec import decode
from aura_goblin.editing import trigger_of
from aura_goblin.serialization import AuraError
from aura_goblin.workspace import Decision, Start, Workspace


def icon(source, **settings):
    return dict(type="cooldown", source=source, show="always", **settings)


FIXED = dict(type="item", item_id=20130)
UPPER = dict(type="equipment_slot", slot=13)
NATIVE = dict(zoom=0.2, cooldownEdge=True)
PAIR = dict(
    type="create",
    group_name="Trinkets",
    icons=[icon(FIXED, display_name="Flask"), icon(UPPER, display_name="Upper slot")],
    layout={"direction": "row"},
)


def approve(state):
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def test_catalogue_verifies_contents_and_bounds_lookup(tmp_path):
    source = tmp_path / "changed.json"
    source.write_text(json.dumps(dict(catalogue._DATA, triggers={})))
    with pytest.raises(RuntimeError):
        catalogue.load(source)
    for component in ("trigger", "icon", "condition", "subregion", "load"):
        result = catalogue.discover(component, "")
        assert len(json.dumps(result).encode()) <= catalogue.MAX_LOOKUP
        assert result["matches"]
    assert catalogue.discover("trigger", "equipment slot")["matches"][0]["writable"]
    assert not catalogue.discover("icon", "iconSource")["matches"][0]["writable"]
    assert catalogue.discover("condition", "glow", selected="aura")["matches"][0]["writable"]
    assert not catalogue.discover("condition", "glow", selected="cooldown")["matches"][0][
        "writable"
    ]
    assert catalogue.discover("trigger", "made up")["matches"] == []


def test_discovery_scopes_count_examples_and_load_rules_to_reviewed_fields():
    result = catalogue.discover("subregion", "inventory count", selected="cooldown", item_id=13446)
    (stock,) = result["matches"]
    assert stock["writable"] and stock["example"] == {"inventory_count": 13446}
    assert not catalogue.discover("subregion", "inventory count", selected="aura")["matches"][0][
        "writable"
    ]
    assert (
        catalogue.discover("subregion", "font", selected="aura")["matches"][0]["via"]
        == "countdown.size"
    )
    fonts = catalogue.discover("subregion", "font", selected="cooldown")["matches"]
    assert {"count_text.size", "count_text.font"} <= {item["count_via"] for item in fonts}
    assert (
        catalogue.discover("subregion", "text_anchorXOffset")["matches"][0]["via"] == "countdown.x"
    )
    count = catalogue.discover("trigger", "Item Count")["matches"][0]
    assert count["via"] == "activation.filters" and count["display"]["via"] == stock["via"]
    result = catalogue.discover("load", "player class")
    assert "AuraGoblin" in result["scope"] and "subset of ForeverAuras" in result["scope"]
    (selector,) = result["matches"]
    assert selector["id"] == "class" and selector["via"] == "load" and selector["writable"]
    assert "PALADIN" in selector["enum"] and "clear" in selector["enum"]
    assert "AuraGoblin" in ai.INSTRUCTIONS and "supplied evidence" in ai.INSTRUCTIONS
    combat = catalogue.discover("load", "combat")["matches"][0]
    assert combat["via"] == "load" and combat["enum"] == [True, False, "clear"]
    assert not catalogue.discover("load", "never")["matches"][0]["writable"]


def test_display_lookup_distinguishes_overlay_and_standalone_font_sizes():
    matches = catalogue.discover("display", "font_size")["matches"]
    assert any(m.get("via") == "countdown.size" and m["writable"] for m in matches)
    assert any(m["id"] == "text" and "font_size" in m["fields"] for m in matches)
    selected = catalogue.discover("display", "font size", region="text")["matches"]
    assert [m["id"] for m in selected if m["writable"]] == ["text"]


def test_stock_example_reopens_with_distinct_visibility_and_load():
    paste = (Path(__file__).parents[1] / "examples/m2-stock.txt").read_text().strip()
    state = Workspace.start(Start(mode="edit", paste=paste))
    healing, mana, slot = [v.summary for v in state.node_views()[1:]]
    assert not healing.activation and not healing.load
    assert healing.inventory_count == healing.source.item_id == 13446
    assert mana.inventory_count == mana.source.item_id == 13444
    assert mana.activation.filters[0].minimum == 2 and not mana.load
    assert slot.inventory_count == 13446 and slot.source.slot == 13 and not slot.activation
    assert slot.load == {"combat": True, "alive": True, "mounted": False}


def test_discovery_can_explain_a_limit_after_lookup_without_mutating_the_icon():
    agent = ai.DeepSeek("offline")
    state = Workspace.start(Start(mode="create", recipe="druid"))
    original = state.export_paste()
    text = "The requested alert is unavailable. " + "A longer explanation. " * 30
    assert 550 < len(text) <= 1200

    def respond(messages, info):
        proposal = info.output_tools[0].parameters_json_schema["$defs"]["Propose"]
        assert all(
            key in proposal["description"]
            for key in json.loads(prompt)["capabilities"]["unsupported"]
        )
        if info.function_tools:
            part = ToolCallPart(info.function_tools[0].name, dict(component="icon", query="sound"))
        else:
            part = ToolCallPart(
                info.output_tools[0].name, {"result": {"kind": "explain", "answer": text}}
            )
        return ModelResponse(parts=[part])

    prompt = ai.context(state, "Can this play a timed sound?")
    assert "sound" in json.loads(prompt)["capabilities"]["unsupported"]
    with agent.agent.override(model=FunctionModel(respond)):
        result = asyncio.run(agent.respond(prompt))
    assert result.requests == 2
    ai.handle_reply(state, prompt, result.reply)
    assert (
        state.messages[-1].text == text and not state.pending and state.export_paste() == original
    )
    with pytest.raises(ValidationError):
        ai.Explain(answer="x" * 1201)


@pytest.mark.parametrize(
    "load",
    [
        {},
        {"alive": 0},
        {"combat": "false"},
        {"class": True},
        {"class": "MYSTERY"},
        {"class": 1486},
        {"never": False},
    ],
)
def test_model_cannot_write_unknown_or_invalid_load_settings(load):
    with pytest.raises(ValidationError):
        ai.Edit(type="edit", target="root", load=load)


def test_count_id_scope_and_load_edits_survive_group_context():
    state = Workspace.start(Start(mode="create"))
    config = dict(inventory_count=76543, load={"combat": False, "mounted": True})
    pair = dict(type="create", icons=[icon(FIXED), icon(UPPER, **config)])
    reply = ai.Propose(base_revision=0, design=pair)
    with pytest.raises(AuraError, match="offered item"):
        ai.handle_reply(state, ai.context(state, "Make two icons"), reply)
    assert state.empty and not state.pending
    ai.handle_reply(state, ai.context(state, "Diamond Flask and count item 76543"), reply)
    draft = approve(state)
    state = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    state.select("node_3")
    prompt = ai.context(state, "Remove the quantity and allow mounted or unmounted")
    data = json.loads(prompt)
    for item in (data["icon"], data["group"][2]):
        assert item["inventory_count"] == 76543 and item["load"] == config["load"]
    assert 76543 in data["capabilities"]["exact_item_ids"]
    assert {"inventory_count", "load"} <= set(data["capabilities"]["selected_fields"])
    edit = dict(type="edit", target="node_3", load={"mounted": "clear"})
    with pytest.raises(AuraError, match="offered item"):
        ai.handle_reply(
            state, prompt, ai.Propose(base_revision=0, design=edit | {"inventory_count": 99999})
        )
    ai.handle_reply(
        state, prompt, ai.Propose(base_revision=0, design=edit | {"inventory_count": "clear"})
    )
    result = approve(state)
    assert draft["c"][1] == result["c"][1]
    assert result["c"][2]["load"] == {"use_combat": False}
    assert 2 not in result["c"][2]["triggers"] and 2 not in result["c"][2]["subRegions"]


@pytest.mark.parametrize(
    "bad",
    [{"zoom": 0.123}, {"zoom": True}, {"cooldownSwipe": 1}, {"custom": "x"}, {"path": True}, {}],
)
def test_unreviewed_writes_rejected(bad):
    with pytest.raises(ValidationError):
        ai.Edit(type="edit", target="root", native=bad)


def test_only_offered_ids_and_current_revisions_are_accepted():
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, "Track my trinket")
    design = dict(type="create", icons=[icon(dict(type="item", item_id=87654))])
    reply = ai.Propose(base_revision=0, design=design)
    with pytest.raises(AuraError, match="offered item"):
        ai.handle_reply(state, prompt, reply)
    assert state.empty and not state.pending
    ai.handle_reply(state, ai.context(state, "Track item 87654"), reply)
    assert trigger_of(approve(state)["d"])["itemName"] == 87654
    with pytest.raises(AuraError, match="changed"):
        ai.handle_reply(state, prompt, reply)
    with pytest.raises(ValidationError):
        ai.Propose(
            base_revision=1, design=dict(type="create", icons=[icon(UPPER, spell="id/12345")])
        )
    stale = state.model_copy(update={"catalogue_id": "older"})
    with pytest.raises(AuraError):
        stale.export_paste()


@pytest.mark.parametrize("allow_lookup", [True, False])
def test_discovery_once_with_charge_and_scoped_output(tmp_path, monkeypatch, allow_lookup):
    agent = ai.DeepSeek("offline")
    calls = []

    def reply(messages, info):
        calls.append(info)
        (tool,) = info.output_tools
        definitions = tool.parameters_json_schema["$defs"]
        assert definitions["Native"] == catalogue.schema()
        assert definitions["Load"] == catalogue.load_schema()
        count = definitions["Cooldown"]["properties"]["inventory_count"]
        assert count["$ref"] == "#/$defs/ItemId"
        assert "spell" not in definitions["Cooldown"]["properties"]
        assert "source" in definitions["Cooldown"]["required"]
        assert 20130 in definitions["ItemId"]["enum"]
        for kind in ("Item", "ItemCount", "ItemEquipped"):
            assert definitions[kind]["properties"]["item_id"]["$ref"] == "#/$defs/ItemId"
        assert 4 not in definitions["EquipmentSlot"]["properties"]["slot"]["enum"]
        if allow_lookup and len(calls) == 1:
            lookup = next(t for t in info.function_tools if t.name == "get_capabilities")
            part = ToolCallPart(lookup.name, dict(component="icon", query="zoom"))
        else:
            assert not info.function_tools
            if allow_lookup:
                result = next(p for p in messages[-1].parts if isinstance(p, ToolReturnPart))
                assert result.content["matches"][0]["multipleOf"] == 0.01
            part = ToolCallPart(
                tool.name,
                dict(result=dict(kind="propose", unmet_request=None, base_revision=0, design=PAIR)),
            )
        return ModelResponse(
            parts=[part],
            usage=RequestUsage(input_tokens=150, output_tokens=30, cost=Decimal("0.0001")),
            provider_details={"cost": 0.0001},
        )

    monkeypatch.setenv(
        "AURAGOBLIN_DAILY_TOKENS", str(ai.RESERVE + (ai.FOLLOWUP if allow_lookup else 0))
    )
    monkeypatch.setattr(ai, "configured", lambda: agent)
    path = tmp_path / "draft.db"
    with agent.agent.override(model=FunctionModel(reply)), TestClient(create_app(path)) as client:
        start = client.post("/sessions", json={"mode": "create"}).json()
        url = "/sessions/" + start["id"]
        turn = dict(
            text="Diamond Flask and upper trinket", turn_id="pair", base_revision=0, assisted=True
        )
        response = client.post(url + "/turns", json=turn)
        assert response.status_code == 200, response.text
        assert response.json()["pending"]
        assert client.post(url + "/turns", json=turn).json() == response.json()
        assert len(calls) == 1 + allow_lookup
    with closing(sqlite3.connect(path)) as db:
        assert db.execute("SELECT tokens,micros,settled FROM charges").fetchall() == [
            (180 * len(calls), 100 * len(calls), 1)
        ]


def test_manual_design_and_native_fields_require_review(tmp_path):
    with TestClient(create_app(tmp_path / "test.db")) as client:
        meta = client.get("/catalogue/icon").json()
        assert meta["load"] == catalogue.load_schema()
        assert "trinket" in meta["slots"]["13"] and "items" not in meta
        assert client.get("/catalogue/game?kind=item&q=20130").json()["matches"] == [
            {"item_id": 20130, "name": "Diamond Flask"}
        ]
        created = client.post("/sessions", json={"mode": "create"}).json()
        url = "/sessions/" + created["id"]

        def change(revision, design):
            data = dict(base_revision=revision, design=design, catalogue_id=meta["id"])
            assert (
                client.post(url + "/customize", json=data | {"catalogue_id": "stale"}).status_code
                == 409
            )
            draft = client.post(url + "/customize", json=data).json()
            assert draft["revision"] == revision
            assert client.post(url + "/customize", json=data).status_code == 409
            response = client.post(
                url + "/decisions",
                json=dict(base_revision=revision, proposal_id=draft["pending"]["id"], accept=True),
            )
            assert response.status_code == 200

        change(0, PAIR)
        change(
            1,
            dict(
                type="edit",
                target="node_3",
                native=NATIVE,
                show="cooldown",
                load={"alive": True, "class": "HUNTER"},
                inventory_count=13444,
            ),
        )
        hud = decode(client.post(url + "/export", json={"base_revision": 2}).json()["paste"])
        fixed, slot = hud["c"].values()
        assert trigger_of(fixed)["itemName"] == 20130 and not fixed.get("zoom")
        assert (
            trigger_of(slot)["itemSlot"] == 13
            and slot["zoom"] == 0.2
            and slot["cooldownEdge"] is True
        )
        assert trigger_of(slot)["genericShowOn"] == "showOnCooldown"
        assert slot["load"] == {
            "use_alive": True,
            "use_class_and_spec": True,
            "class_and_spec": {"single": 1485, "multi": {}},
        }
        assert slot["triggers"][2]["trigger"]["itemName"] == 13444
        assert slot["subRegions"][2]["text_text"] == "%2.stacks"


def test_condition_and_primary_source_constraints():
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, "Judgement cooldown")
    for source in (FIXED, UPPER):
        with pytest.raises(ValidationError):
            ai.Propose(
                base_revision=0,
                design=dict(type="create", icons=[icon(source) | {"show": "ready"}]),
            )
    for item in ("item_count", "item_equipped"):
        assert any(
            m["writable"] and m.get("type") == item
            for m in catalogue.discover("trigger", "item")["matches"]
        )
    filters = [dict(type="item_count", item_id=88888, minimum=3)]
    unseen = ai.Propose(
        base_revision=0,
        design=dict(type="create", icons=[icon(FIXED, activation={"filters": filters})]),
    )
    with pytest.raises(AuraError, match="offered item"):
        ai.handle_reply(state, prompt, unseen)
    assert state.empty and not state.pending
    with pytest.raises(ValidationError):
        ai.Propose(
            base_revision=0,
            design=dict(
                type="create", icons=[icon(FIXED, activation={"mode": "any", "filters": filters})]
            ),
        )


def test_composed_timer_conversation(pytestconfig):
    state = Workspace.start(Start(mode="create"))
    agent = ai.configured() if pytestconfig.getoption("--m1-live") else None
    if pytestconfig.getoption("--m1-live"):
        assert agent
    filters = [
        dict(type="item_equipped", item_id=20130, slot=13),
        dict(type="item_count", item_id=13446, minimum=2),
    ]
    request = (
        "Build a cooldown icon for whatever is in my upper trinket slot. "
        "Show it only while that slot is on cooldown, Diamond Flask is equipped in "
        "that slot and I have at least two Major Healing Potions in my bags."
    )
    prompt = ai.context(state, request)
    if agent:
        result = asyncio.run(agent.respond(prompt))
        print("Composed turn", result.requests, result.tokens, result.cost)
        assert result.requests <= 2 and result.cost is not None and result.cost <= Decimal("0.023")
        reply = result.reply
    else:
        timer = icon(UPPER, activation={"filters": filters}) | {"show": "cooldown"}
        reply = ai.Propose(base_revision=0, design=dict(type="create", icons=[timer]))
    hits = result.hits if agent else ai.gamedata.current().search("item", ["Major Healing Potion"])
    ai.handle_reply(state, prompt, reply, hits)
    assert state.pending and state.empty
    tr = approve(state)["d"]["triggers"]
    assert tr["activeTriggerMode"] == 1 and tr["disjunctive"] == "all"
    assert (
        tr[1]["trigger"]["itemSlot"] == 13 and tr[1]["trigger"]["genericShowOn"] == "showOnCooldown"
    )
    checks = {tr[i]["trigger"]["event"]: tr[i]["trigger"] for i in (2, 3)}
    assert checks["Item Count"]["itemName"] == 13446 and checks["Item Count"]["count"] == 2
    assert (
        checks["Item Equipped"]["itemName"] == 20130 and checks["Item Equipped"]["itemSlot"] == 13
    )
    prompt = ai.context(state, "Remove both requirements")
    assert len(json.loads(prompt)["icon"]["activation"]["filters"]) == 2
    ai.handle_reply(
        state,
        prompt,
        ai.Propose(base_revision=1, design=ai.Edit(type="edit", target="root", activation="clear")),
    )
    assert 2 not in approve(state)["d"]["triggers"]


@pytest.mark.parametrize(
    "request_text,expected",
    [
        (
            "Two cooldown icons in one row, both always visible. First track Diamond Flask itself, second follow whatever is in my upper trinket slot.",
            [("itemName", 20130), ("itemSlot", 13)],
        ),
        (
            "Make a row of always visible cooldown icons for Major Healing Potion, Major Mana Potion and Heavy Runecloth Bandage, in that order.",
            [("itemName", 13446), ("itemName", 13444), ("itemName", 14530)],
        ),
        (
            "Show a cooldown icon for what is in my main hand and a fixed cooldown for item ID 87654. Keep both visible.",
            [("itemSlot", 16), ("itemName", 87654)],
        ),
    ],
)
def test_item_conversation(request_text, expected, pytestconfig):
    state = Workspace.start(Start(mode="create"))
    prompt = ai.context(state, request_text)
    if pytestconfig.getoption("--m1-live"):
        agent = ai.configured()
        assert agent
        result = asyncio.run(agent.respond(prompt))
        print("Item turn", result.requests, result.tokens, result.cost)
        assert result.requests <= 2 and result.cost is not None and result.cost <= Decimal("0.023")
        proposal = result.reply
    else:
        icons = [
            icon(
                {"type": "item", "item_id": i}
                if k == "itemName"
                else {"type": "equipment_slot", "slot": i}
            )
            for k, i in expected
        ]
        proposal = ai.Propose(base_revision=0, design=dict(type="create", icons=icons))
    ai.handle_reply(
        state, prompt, proposal, result.hits if pytestconfig.getoption("--m1-live") else ()
    )
    assert state.pending and state.empty
    hud = approve(state)
    for member, (key, value) in zip(hud["c"].values(), expected, strict=True):
        trigger = trigger_of(member)
        assert trigger[key] == value and trigger["genericShowOn"] == "showAlways"
