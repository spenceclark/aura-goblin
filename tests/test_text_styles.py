"""Shared icon subtexts, from the model's scoped design through native export."""

import asyncio
import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError
from pydantic_ai.messages import ModelResponse, ToolCallPart
from pydantic_ai.models.function import FunctionModel

from aura_goblin import inference as ai
from aura_goblin.codec import decode
from aura_goblin.design import Cooldown
from aura_goblin.editing import CountText, check_icon_edit
from aura_goblin.serialization import AuraError, equal
from aura_goblin.text_style import TextStyle
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

ITEM = dict(type="item", item_id=13446)
ICON = dict(type="cooldown", source=ITEM, show="always", inventory_count=13446)
AURA = dict(type="aura", spell="paladin/Judgement", unit="target", caster="mine")
REQUEST = "change the text size on each icon to be 10"
CONSUMABLES = Path(__file__).parents[1] / "examples/m2-consumables.txt"
STYLE = dict(
    font="Arial Narrow",
    color="#AABBCC",
    opacity=0.5,
    size=10,
    outline="THICKOUTLINE",
    shadow_color="#FFEEDD",
    shadow_opacity=0.75,
    shadow_x=2,
    shadow_y=-1,
    anchor="TOPLEFT",
    x=3,
    y=-6,
    align="LEFT",
    rotation="RIGHT",
)


def propose(state, **design):
    reply = ai.Propose.model_validate(dict(base_revision=state.revision, design=design))
    ai.handle_reply(state, ai.context(state, "Major Healing Potion and Judgement"), reply)


def accept(state):
    assert state.pending
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def edit(state, **settings):
    propose(state, type="edit", target="root", **settings)
    return accept(state)["d"]


def test_each_icons_timer_and_quantity_in_one_review_and_undo(pytestconfig):
    original = CONSUMABLES.read_text().strip()
    state = Workspace.start(Start(mode="edit", paste=original))
    prompt = ai.context(state, REQUEST)
    members = json.loads(prompt)["group"][1:]
    assert len(members) == 4 and all(m["count_text"]["size"] == 14 for m in members)
    assert all(m["client_countdown"] for m in members)

    def revise(messages, info):
        (tool,) = info.output_tools
        defs = tool.parameters_json_schema["$defs"]
        props = defs["Edit"]["properties"]
        assert props["countdown"]["$ref"] == "#/$defs/TextStyle"
        assert "count_text" in props and "red_below" not in defs["TextStyle"]["properties"]
        assert "text" in defs["StyleAll"]["properties"]
        assert defs["StyleAll"]["properties"]["native"] == props["native"]
        result = dict(
            kind="propose",
            unmet_request=None,
            base_revision=0,
            design=dict(type="style_all", text={"size": 10}),
        )
        return ModelResponse(parts=[ToolCallPart(tool.name, {"result": result})])

    if pytestconfig.getoption("--m1-live"):
        agent = ai.configured()
        assert agent
        result = asyncio.run(agent.respond(prompt))
        assert result.cost is not None and result.requests <= 2
        print(ai.MODEL, result.reply.model_dump(exclude_none=True), result.cost)
    else:
        agent = ai.DeepSeek("offline-placeholder")
        with agent.agent.override(model=FunctionModel(revise)):
            result = asyncio.run(agent.respond(prompt))
    ai.handle_reply(state, prompt, result.reply, result.hits)
    assert state.pending and len(state.pending.changes) == 8, result.reply
    assert all("10 px" in change for change in state.pending.changes)
    updated = accept(state)
    before = decode(original)
    assert equal(before["d"], updated["d"])
    for index, row in updated["c"].items():
        parts = row["subRegions"]
        assert [parts[k]["text_text"] for k in (2, 3)] == ["%2.stacks", "%p"]
        assert parts[2]["text_fontSize"] == parts[3]["text_fontSize"] == 10
        assert row["cooldownTextDisabled"] is True
        for key, value in before["c"][index].items():
            if key not in ("subRegions", "cooldownTextDisabled"):
                assert equal(row[key], value)
    paste = state.export_paste()
    reopened = Workspace.start(Start(mode="edit", paste=paste))
    for member in json.loads(ai.context(reopened, REQUEST))["group"][1:]:
        assert member["countdown"]["size"] == member["count_text"]["size"] == 10
    state.navigate(Navigate(direction="undo", base_revision=1))
    assert state.export_paste() == original
    state.navigate(Navigate(direction="redo", base_revision=2))
    assert state.export_paste() == paste


def test_group_font_then_countdown_colour(pytestconfig):
    """Replay both turns on the same approved 10 px consumables HUD."""
    state = Workspace.start(Start(mode="edit", paste=CONSUMABLES.read_text().strip()))
    seed = ai.Propose.model_validate(
        dict(base_revision=0, design=dict(type="style_all", text={"size": 10}))
    )
    ai.handle_reply(state, ai.context(state, REQUEST), seed)
    initial = accept(state)
    assert len(initial["c"]) == 4
    first = "Change the font to Arial Narrow and the colour to gold (#FFD700) on all 4 icons."
    second = "Now change just the countdown colour to cyan (#00FFFF)."
    provider = None
    if pytestconfig.getoption("--m1-live"):
        provider = ai.configured()
        assert provider, "Configure DeepSeek for the live two-turn regression."

    async def turn(request, **offline_style):
        prompt = ai.context(state, request)
        if request == second:
            data = json.loads(prompt)
            assert {"role": "user", "text": first} in data["previous"]
            for member in data["group"][1:]:
                for layer in ("countdown", "count_text"):
                    assert member[layer]["font"] == "Arial Narrow"
                    assert member[layer]["color"] == "#FFD700"
                    assert member[layer]["size"] == 10
        if provider:
            result = await provider.respond(prompt)
            assert result.cost is not None and result.requests <= 2
            print(ai.MODEL, result.reply.model_dump(exclude_none=True), result.cost)
            ai.handle_reply(state, prompt, result.reply, result.hits)
        else:
            reply = ai.Propose.model_validate(
                dict(base_revision=state.revision, design=dict(type="style_all", **offline_style))
            )
            ai.handle_reply(state, prompt, reply)
        return accept(state)

    def check_export(before, after, *, countdown_only):
        # Compare the entire native export, including the count token and trigger bindings.
        expected = {}
        for index, row in before["c"].items():
            parts = dict(row["subRegions"])
            assert [parts[k]["text_text"] for k in (2, 3)] == ["%2.stacks", "%p"]
            assert parts[2]["text_fontSize"] == parts[3]["text_fontSize"] == 10
            if countdown_only:
                parts[3] = {**parts[3], "text_color": {1: 0, 2: 1, 3: 1, 4: 1}}
            else:
                gold = {1: 1, 2: 215 / 255, 3: 0, 4: 1}
                for layer in (2, 3):
                    parts[layer] = {**parts[layer], "text_font": "Arial Narrow", "text_color": gold}
            expected[index] = {**row, "subRegions": parts}
            assert equal(expected[index], after["c"][index]), f"Unexpected edit on icon {index}"
        assert equal({**before, "c": expected}, after)
        paste = state.export_paste()
        reopened = Workspace.start(Start(mode="edit", paste=paste))
        for member in reopened.node_views()[1:]:
            timer, count = member.summary.countdown_style, member.summary.count_text
            assert timer.font == count.font == "Arial Narrow"
            assert timer.size == count.size == 10
            assert count.color == "#FFD700"
            assert timer.color == ("#00FFFF" if countdown_only else "#FFD700")
        return paste

    async def run():
        styled = await turn(first, text={"font": "Arial Narrow", "color": "#FFD700"})
        gold = check_export(initial, styled, countdown_only=False)
        updated = await turn(second, countdown={"color": "#00FFFF"})
        cyan = check_export(styled, updated, countdown_only=True)
        state.navigate(Navigate(direction="undo", base_revision=state.revision))
        assert state.export_paste() == gold
        state.navigate(Navigate(direction="redo", base_revision=state.revision))
        assert state.export_paste() == cyan

    asyncio.run(run())


def test_group_zoom_then_font_preserves_long_aura_units(pytestconfig):
    paste = (CONSUMABLES.parent / "priest-tracker.txt").read_text().strip()
    state = Workspace.start(Start(mode="edit", paste=paste))
    provider = ai.configured() if pytestconfig.getoption("--m1-live") else None
    if pytestconfig.getoption("--m1-live"):
        assert provider

    def turn(request, *, clarification=None, **style):
        prompt = ai.context(state, request)
        if provider:
            result = runner.run(provider.respond(prompt))
            ai.handle_reply(state, prompt, result.reply, result.hits)
            if clarification and isinstance(result.reply, ai.Ask):
                assert not state.pending
                prompt = ai.context(state, clarification)
                result = runner.run(provider.respond(prompt))
                ai.handle_reply(state, prompt, result.reply, result.hits)
            assert state.pending, result.reply.model_dump(exclude_none=True)
        else:
            reply = ai.Response.model_validate(
                dict(
                    result=dict(
                        kind="propose",
                        base_revision=state.revision,
                        unmet_request=None,
                        design=dict(type="style_all", **style),
                    )
                )
            ).result
            ai.handle_reply(state, prompt, reply)
        return accept(state)

    before = decode(paste)
    with asyncio.Runner() as runner:
        zoomed = turn("can you set Zoom on all icons to 20%", native=dict(zoom=0.2))
        assert equal(
            zoomed, {**before, "c": {i: {**row, "zoom": 0.2} for i, row in before["c"].items()}}
        )
        checkpoint = state.export_paste()
        styled = turn(
            "can you set font-size for all text element on icons to by 10pt and Quazi face",
            clarification='Use exactly "Quazi", 10 px, for all five icons.',
            text=dict(size=10, font="Quazi"),
        )
    assert equal(styled["d"], zoomed["d"])
    for i, row in styled["c"].items():
        original = zoomed["c"][i]
        [timer] = [p for p in row["subRegions"].values() if p.get("text_text") == "%p"]
        assert (timer["text_font"], timer["text_fontSize"]) == ("Quazi", 10)
        assert equal(
            row, {**original, "subRegions": row["subRegions"], "cooldownTextDisabled": True}
        )
        if i in (4, 5):
            assert timer["text_text_format_p_time_format"] == -3
    reopened = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    assert reopened.summary("node_5").time_format == "compact"
    assert reopened.summary("node_6").time_format == "compact"
    state.navigate(Navigate(direction="undo", base_revision=state.revision))
    assert state.export_paste() == checkpoint


def test_explicit_seconds_survive_font_only_change_and_can_be_repaired():
    state = Workspace.start(Start(mode="create", recipe="druid"))
    old = edit(state, countdown=dict(time_format="seconds", size=17, red_below=3))
    assert state.summary().time_format == "seconds"
    state = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    styled = edit(state, countdown=dict(font="Quazi"))
    [index] = [i for i, part in old["subRegions"].items() if part.get("text_text") == "%p"]
    part = old["subRegions"][index]
    assert part["text_text_format_p_time_format"] == -2
    assert equal(styled["subRegions"][index], {**part, "text_font": "Quazi"})
    assert (
        json.loads(ai.context(state, "How are times shown?"))["icon"]["countdown"]["time_format"]
        == "seconds"
    )
    restored = edit(state, countdown=dict(time_format="compact"))
    assert equal(
        restored["subRegions"][index],
        {**part, "text_font": "Quazi", "text_text_format_p_time_format": -3},
    )
    assert equal(restored["conditions"], old["conditions"])
    assert state.summary().time_format == "compact"


@pytest.mark.parametrize(
    "settings", [{"zoom": 20}, {"zoom": True}, {"zoom": 0.123}, {"unknown": True}]
)
def test_style_all_rejects_invalid_native_settings_without_applying_any_edits(settings):
    state = Workspace.start(Start(mode="edit", paste=CONSUMABLES.read_text().strip()))
    before = state.export_paste()
    with pytest.raises((AuraError, ValidationError)):
        propose(state, type="style_all", native=settings, text=dict(size=12))
    assert state.export_paste() == before and not state.pending


def test_group_layer_overrides_preserve_other_text():
    state = Workspace.start(Start(mode="create"))
    propose(state, type="create", icons=[ICON, ICON | dict(show="cooldown")])
    accept(state)
    propose(state, type="style_all", text={"size": 10, "color": "#FFD700"}, count_text={"size": 12})
    styled = accept(state)["c"]
    propose(state, type="style_all", countdown={"size": 15})
    timers = accept(state)["c"]
    propose(state, type="style_all", count_text={"size": 9})
    counts = accept(state)["c"]
    for index, row in styled.items():
        parts = row["subRegions"]
        assert parts[2]["text_fontSize"] == 12 and parts[3]["text_fontSize"] == 10
        assert parts[2]["text_color"] == parts[3]["text_color"] == {1: 1, 2: 215 / 255, 3: 0, 4: 1}
        assert equal(parts[2], timers[index]["subRegions"][2])
        assert equal(timers[index]["subRegions"][3], counts[index]["subRegions"][3])
        assert counts[index]["subRegions"][3]["text_fontSize"] == 15
        assert counts[index]["subRegions"][2]["text_fontSize"] == 9


def test_independent_styles_rebind_remove_and_restore_count():
    state = Workspace.start(Start(mode="create"))
    propose(
        state,
        type="create",
        icons=[
            ICON | dict(countdown=STYLE, count_text=STYLE | dict(visible=False, outline="NONE"))
        ],
    )
    row = accept(state)["d"]
    timer = row["subRegions"][3]
    count = row["subRegions"][2]
    assert count["text_visible"] is False and count["text_fontType"] == "None"
    assert timer["text_color"] == {1: 170 / 255, 2: 187 / 255, 3: 204 / 255, 4: 0.5}
    assert timer["text_shadowColor"][4] == 0.75
    assert timer["anchor_point"] == timer["text_selfPoint"] == "TOPLEFT"
    state = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    data = json.loads(ai.context(state, "Change the font"))
    assert {"count_text", "countdown"} <= set(data["capabilities"]["selected_fields"])
    for key, value in STYLE.items():
        assert getattr(state.summary().countdown_style, key) == value
    changed = edit(state, count_text={"color": "#FFFFFF"})["subRegions"]
    assert equal(changed[3], timer)
    assert changed[2]["text_visible"] is False and changed[2]["text_color"][4] == 0.5
    assert state.summary().count_text.color == "#FFFFFF"
    assert "Inventory count" in str(state.latest)
    changed = edit(state, activation={"filters": [dict(type="item_equipped", item_id=13446)]})[
        "subRegions"
    ]
    assert changed[2]["text_text"] == "%3.stacks" and changed[2]["text_font"] == STYLE["font"]
    assert equal(changed[3], timer)
    removed = edit(state, inventory_count="clear")["subRegions"]
    assert len(removed) == 2 and equal(removed[2], timer)
    assert state.summary().inventory_count is None
    with pytest.raises(AuraError, match="inventory count"):
        edit(state, count_text={"size": 11})
    restored = edit(state, inventory_count=13446, count_text={"size": 11})["subRegions"]
    assert restored[2]["text_fontSize"] == 11 and equal(restored[3], timer)
    assert edit(state, countdown={"visible": False})["subRegions"][3]["text_visible"] is False
    assert state.summary().countdown == "Off"
    assert edit(state, countdown={"font": "Morpheus"})["subRegions"][3]["text_visible"] is False
    propose(state, type="edit", target="root", countdown={"font": "Morpheus"})
    assert not state.pending


def test_mixed_group_keeps_aura_warning_and_rejects_partial_revision():
    state = Workspace.start(Start(mode="create"))
    propose(
        state,
        type="create",
        icons=[AURA | dict(countdown={"red_below": 2}), ICON | dict(count_text=STYLE)],
    )
    before = accept(state)["c"]
    quantity = dict(type="edit", target="node_3", count_text={"size": 12})
    aura = dict(type="edit", target="node_2", countdown=STYLE)
    with pytest.raises(AuraError, match="cooldown"):
        propose(state, type="revise", edits=[quantity, aura | dict(count_text=STYLE)])
    assert state.revision == 1 and not state.pending
    propose(state, type="revise", edits=[quantity, aura])
    after = accept(state)["c"]
    assert equal(before[1]["conditions"], after[1]["conditions"])
    assert state.summary("node_2").red_below == 2
    assert state.summary("node_2").countdown_style.color == STYLE["color"]
    assert state.summary("node_3").count_text.size == 12
    assert state.summary("node_3").count_text.font == STYLE["font"]
    assert state.summary("node_3").countdown_style is None
    with pytest.raises(AuraError):
        check_icon_edit(before[2], after[2], (CountText(op="set_count_text", size=13),))


def test_retargeting_keeps_styles_and_normalises_whole_channels():
    state = Workspace.start(Start(mode="create"))
    propose(state, type="create", icons=[ICON | dict(count_text=STYLE, countdown=STYLE)])
    before = accept(state)["d"]
    request = "Switch to Major Mana Potion"
    reply = ai.Propose.model_validate(
        dict(
            base_revision=1,
            design=dict(type="edit", target="root", source=dict(type="item", item_id=13444)),
        )
    )
    ai.handle_reply(state, ai.context(state, request), reply)
    changed = accept(state)["d"]
    assert state.summary().inventory_count == 13444
    assert equal(changed["subRegions"], before["subRegions"])
    restored = edit(state, countdown={"opacity": 1}, count_text={"shadow_opacity": 0})
    assert equal(restored["subRegions"][3]["text_color"][4], 1)
    assert equal(restored["subRegions"][2]["text_shadowColor"][4], 0)


@pytest.mark.parametrize(
    "patch",
    [
        dict(size=5),
        dict(size=81),
        dict(size=True),
        dict(color="#AB3"),
        dict(opacity=1.01),
        dict(shadow_opacity=-0.01),
        dict(anchor="AUTO"),
        dict(rotation=90),
        dict(font="Fonts/Arial.ttf"),
        dict(font="|cFFFF0000"),
        dict(text_text="%c"),
        dict(red_below=2),
    ],
)
def test_styles_are_typed_and_cannot_change_tokens(patch):
    with pytest.raises(ValidationError):
        TextStyle.model_validate(patch)


def test_styles_require_compatible_layers():
    with pytest.raises(ValidationError):
        Cooldown.model_validate(ICON | dict(inventory_count=None, count_text=STYLE))
    with pytest.raises(ValidationError):
        Cooldown.model_validate(
            ICON | dict(inventory_count=None, display={"type": "bar"}, countdown=STYLE)
        )


def test_drafted_regressions_check_both_styles_on_the_correct_member(monkeypatch):
    root = Path(__file__).parents[1]
    monkeypatch.syspath_prepend(str(root / "tools"))
    import langsmith_cases as suite

    source = json.loads((root / "tests/reviewed/potion-stock.json").read_text())
    source["offline"]["design"]["icons"][0].update(
        countdown={"size": 10}, count_text={"color": "#33CCAA"}
    )
    case = suite.draft_cases.Candidate.model_validate(
        {key: source[key] for key in ("request", "criteria", "offline")}
    )
    data = suite.draft_cases.build(case, uuid4())
    suite.verify_offline(data)
    summary = data["members"][0]["summary"]
    assert summary["countdown_style"]["size"] == 10
    assert summary["count_text"]["color"] == "#33CCAA"
    summary["count_text"]["color"] = "#FFFFFF"
    with pytest.raises(suite.ReplayFailure, match="count_text"):
        suite.verify_offline(data)
