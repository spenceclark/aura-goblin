"""Exercise the browser's design and assisted edit routes without a network model."""

import json
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from pydantic_ai.messages import ModelResponse, ToolCallPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.usage import RequestUsage

from aura_goblin import catalogue, inference
from aura_goblin.api import create_app
from aura_goblin.codec import decode
from aura_goblin.editing import trigger_of
from aura_goblin.serialization import equal

BAR = {
    "type": "cooldown",
    "source": {"type": "equipment_slot", "slot": 14},
    "show": "cooldown",
    "display": {"type": "bar", "color": "#00FF00", "progress": "remaining"},
}
TEXT = {
    "type": "aura",
    "spell": "druid/Rejuvenation",
    "unit": "player",
    "caster": "mine",
    "display": {"type": "text", "format": "remaining", "font_size": 20},
}


@pytest.fixture
def agent(monkeypatch):
    offline = inference.DeepSeek("offline")
    monkeypatch.setattr(inference, "configured", lambda: offline)
    return offline


@pytest.fixture
def client(tmp_path, agent):
    with TestClient(create_app(tmp_path / "displays.db")) as api:
        yield api


def post(client, url, **payload):
    response = client.post(url, json=payload)
    assert response.status_code == (201 if url == "/sessions" else 200), response.text
    return response.json()


def approve(client, url, draft):
    assert draft["pending"]["changes"]
    return post(
        client,
        url + "/decisions",
        proposal_id=draft["pending"]["id"],
        base_revision=draft["revision"],
        accept=True,
    )


def create(client, *members):
    start = post(client, "/sessions", mode="create")
    url = "/sessions/" + start["id"]
    design = {"type": "create", "icons": list(members)}
    if len(members) > 1:
        design["layout"] = {"direction": "column", "spacing": 9}
    draft = post(
        client, url + "/customize", base_revision=0, catalogue_id=catalogue.ID, design=design
    )
    assert draft["revision"] == 0
    assert approve(client, url, draft)["revision"] == 1
    return url, post(client, url + "/export", base_revision=1)["paste"]


@pytest.mark.parametrize("member", [BAR, TEXT], ids=["bar", "text"])
def test_manual_creation_patch_and_history(client, member):
    url, original = create(client, member)
    before = decode(original)["d"]
    bar = member is BAR
    kind = member["display"]["type"]
    fields = client.get("/catalogue/icon").json()["displays"][kind]["fields"]
    assert before["regionType"] == ("aurabar" if bar else "text")
    if bar:
        assert "elapsed" in fields["progress"]["enum"]
        assert trigger_of(before)["itemSlot"] == 14 and before["inverse"] is False
        patch = {"type": kind, "direction": "vertical_inverse", "progress": "elapsed"}
    else:
        assert "name" in fields["format"]["enum"]
        assert trigger_of(before)["type"] == "secretAura" and before["displayText"] == "%p"
        patch = {"type": kind, "format": "name"}
    draft = post(
        client,
        url + "/customize",
        base_revision=1,
        catalogue_id=catalogue.ID,
        design={"type": "edit", "target": "root", "display": patch},
    )
    assert post(client, url + "/export", base_revision=1)["paste"] == original
    view = approve(client, url, draft)
    assert view["revision"] == 2 and view["summary"]["display"]["type"] == kind
    updated = post(client, url + "/export", base_revision=2)["paste"]
    after = decode(updated)["d"]
    assert after["uid"] == before["uid"] and equal(after["triggers"], before["triggers"])
    if bar:
        assert after["orientation"] == "VERTICAL_INVERSE" and after["inverse"] is True
        assert equal(after["barColor"], {1: 0, 2: 1, 3: 0, 4: 1})
    else:
        assert after["displayText"] == "%n" and after["fontSize"] == 20
        assert after["fixedWidth"] == after["width"]
    for revision, direction, expected in ((2, "undo", original), (3, "redo", updated)):
        post(client, url + "/history", base_revision=revision, direction=direction)
        assert post(client, url + "/export", base_revision=revision + 1)["paste"] == expected


def assisted_edit(client, agent, original, target, patch):
    imported = post(client, "/sessions", mode="edit", paste=original)
    url = "/sessions/" + imported["id"]
    captured = []

    def respond(messages, info):
        prompt = next(
            part.content for part in messages[0].parts if isinstance(part, UserPromptPart)
        )
        (tool,) = info.output_tools
        captured.append((json.loads(prompt), tool.parameters_json_schema["$defs"]))
        design = {"type": "edit", "target": target, "display": patch}
        reply = {"kind": "propose", "unmet_request": None, "base_revision": 0, "design": design}
        return ModelResponse(
            parts=[ToolCallPart(tool.name, {"result": reply})],
            usage=RequestUsage(input_tokens=100, output_tokens=40, cost=Decimal("0.0001")),
            provider_details={"cost": 0.0001},
        )

    with agent.agent.override(model=FunctionModel(respond)):
        draft = post(
            client,
            url + "/turns",
            text="Make just this display blue.",
            assisted=True,
            base_revision=0,
            selected_node=target,
            turn_id="recolour",
        )
    assert draft["selected"] == ("node_1" if target == "root" else target)
    assert post(client, url + "/export", base_revision=0)["paste"] == original
    approve(client, url, draft)
    updated = post(client, url + "/export", base_revision=1)
    assert updated["mode"] == "update"
    ((context, definitions),) = captured
    assert context["selected_node"] == target
    assert context["icon"]["display"]["type"] == patch["type"]
    assert "display" in context["capabilities"]["selected_fields"]
    assert "native" not in context["capabilities"]["selected_fields"]
    return decode(updated["paste"]), definitions["Edit"]["properties"], context


@pytest.mark.parametrize("member", [BAR, TEXT], ids=["bar", "text"])
def test_standalone_assisted_schema_only_offers_existing_region(client, agent, member):
    _, original = create(client, member)
    kind = member["display"]["type"]
    patch = {"type": kind, "color": "#0000FF"}
    updated, edit, _ = assisted_edit(client, agent, original, "root", patch)
    assert edit["display"]["$ref"] == "#/$defs/" + kind.title()
    assert edit["target"]["enum"] == ["root"]
    assert not {"native", "inventory_count", "countdown", "glow_below"} & edit.keys()
    key = "barColor" if kind == "bar" else "color"
    assert equal(updated["d"][key], {1: 0, 2: 0, 3: 1, 4: 1})


def test_import_mixed_hud_and_edit_just_the_selected_text(client, agent):
    icon = {"type": "cooldown", "source": {"type": "item", "item_id": 13446}, "show": "always"}
    _, original = create(client, icon, BAR, TEXT)
    updated, edit, context = assisted_edit(
        client, agent, original, "node_4", {"type": "text", "color": "#0000FF"}
    )
    assert "node_4" in edit["target"]["enum"]
    assert context["group"][2]["display"]["type"] == "bar"
    assert context["group"][3]["display"]["format"] == "remaining"
    before = decode(original)
    assert equal(before["d"], updated["d"])
    for index in (1, 2):
        assert equal(before["c"][index], updated["c"][index])
    text = updated["c"][3]
    assert equal(text["color"], {1: 0, 2: 0, 3: 1, 4: 1})
    assert equal(before["c"][3], dict(text, color=before["c"][3]["color"]))


def test_incompatible_and_raw_display_edits_leave_the_draft_unchanged(client):
    url, original = create(client, TEXT)
    for patch in (
        {"type": "bar", "progress": "elapsed"},
        {"type": "text", "format": "%c"},
        {"type": "text", "displayText": "custom"},
        {"type": "text", "font_size": -1},
    ):
        response = client.post(
            url + "/customize",
            json={
                "base_revision": 1,
                "catalogue_id": catalogue.ID,
                "design": {"type": "edit", "target": "root", "display": patch},
            },
        )
        assert response.status_code == 422, response.text
        assert client.get(url).json()["pending"] is None
        assert post(client, url + "/export", base_revision=1)["paste"] == original
