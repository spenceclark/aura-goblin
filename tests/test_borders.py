"""Frame layers remain independent of the crop, swipe, glow and inventory text."""

import asyncio
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from aura_goblin import catalogue
from aura_goblin import inference as ai
from aura_goblin.borders import Border
from aura_goblin.codec import decode, encode
from aura_goblin.editing import check_icon, check_icon_edit
from aura_goblin.serialization import AuraError, equal
from aura_goblin.validation import UnsupportedBehaviour
from aura_goblin.workspace import Decision, Navigate, Start, Workspace


def propose(state, **design):
    reply = ai.Propose.model_validate(dict(base_revision=state.revision, design=design))
    ai.handle_reply(state, ai.context(state, "Edit Rejuvenation or item 13446"), reply)


def accept(state):
    assert state.pending
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def edit(state, **settings):
    propose(state, type="edit", target="root", **settings)
    return accept(state)["d"]


def test_creation_reimport_independent_layers_and_undo():
    state = Workspace.start(Start(mode="create"))
    propose(
        state,
        type="create",
        icons=[
            dict(
                type="aura",
                spell="druid/Rejuvenation",
                unit="player",
                visibility="always",
                glow_when_missing=True,
                glow_below=3,
                countdown=dict(size=17, red_below=2),
                native=dict(zoom=0.2, cooldownEdge=True),
                border=dict(
                    size=3,
                    color="#FF8000",
                    texture="Square Full White",
                    offset=-1,
                    opacity=0.65,
                    pixel_perfect=True,
                    layer_alpha=0.75,
                ),
            )
        ],
    )
    first = accept(state)["d"]
    index = len(first["subRegions"])
    assert first["subRegions"][index] == dict(
        type="subborder",
        border_visible=True,
        border_size=3,
        border_color={1: 1, 2: 128 / 255, 3: 0, 4: 0.65},
        border_edge="Square Full White",
        border_offset=-1,
        border_ppscale=True,
        border_alpha=0.75,
    )
    assert "Border 1" in state.summary().description
    state = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    second = edit(state, border=dict(layer="new", color="#000000", size=1))
    checkpoint = state.export_paste()
    assert equal(second["conditions"], first["conditions"])
    assert len(state.summary().borders) == 2
    with pytest.raises(UnsupportedBehaviour):
        edit(state, border=dict(size=2))
    with pytest.raises(UnsupportedBehaviour):
        edit(state, border=dict(layer=3, size=2))
    changed = edit(state, border=dict(layer=2, offset=4, texture="Blizzard Dialog"))
    assert equal(changed["subRegions"][index], first["subRegions"][index])
    assert changed["subRegions"][index + 1]["border_offset"] == 4
    state.navigate(Navigate(direction="undo", base_revision=state.revision))
    assert state.export_paste() == checkpoint
    hidden = edit(state, border=dict(layer="all", visible=False))
    expected = dict(second["subRegions"])
    for i in (index, index + 1):
        expected[i] = {**expected[i], "border_visible": False}
    assert equal(hidden, {**second, "subRegions": expected})
    assert all(not b.visible for b in state.summary().borders)
    with pytest.raises(AuraError):
        check_icon_edit(second, hidden, ())


def test_item_border_survives_new_counts_timers_and_filter_rebinding():
    state = Workspace.start(Start(mode="create"))
    propose(
        state,
        type="create",
        icons=[
            dict(
                type="cooldown",
                source=dict(type="item", item_id=13446),
                show="always",
                border=dict(size=2),
            )
        ],
    )
    initial = accept(state)["d"]
    assert initial["subRegions"][2]["type"] == "subborder"
    with_count = edit(
        state,
        inventory_count=13446,
        count_text=dict(size=11),
        countdown=dict(size=13),
        border=dict(offset=2),
    )
    assert state.summary().inventory_count == 13446 and state.summary().count_text.size == 11
    assert with_count["subRegions"][2]["border_offset"] == 2
    edit(state, count_text=dict(size=12))
    assert state.summary().count_text.size == 12
    cleared = edit(state, inventory_count="clear")
    assert state.summary().inventory_count is None
    assert equal(cleared["subRegions"][2], with_count["subRegions"][2])
    assert state.summary().countdown_style.size == 13


def test_group_mixed_visibility_repeated_hide_never_adds_a_frame():
    state = Workspace.start(
        Start(
            mode="edit",
            paste=(Path(__file__).parents[1] / "examples/priest-tracker.txt").read_text().strip(),
        )
    )
    propose(state, type="edit", target="node_2", border=dict(size=2))
    original = accept(state)
    propose(state, type="style_all", border=dict(visible=False))
    updated = accept(state)
    assert equal(updated["d"], original["d"])
    assert all(equal(updated["c"][i], original["c"][i]) for i in (2, 3, 4, 5))
    assert not state.summary("node_2").borders[0].visible
    propose(
        state, type="style_all", border=dict(visible=True, color="#0080FF"), native=dict(zoom=0.15)
    )
    accept(state)
    for node in state.node_views()[1:]:
        assert node.summary.properties["zoom"] == 0.15
        assert node.summary.borders[0].color == "#0080FF"
    assert all(
        len(m["borders"]) == 1
        for m in json.loads(ai.context(state, "Read the settings"))["group"][1:]
    )


@pytest.mark.parametrize(
    "bad",
    [
        {},
        dict(layer=0, size=1),
        dict(size=True),
        dict(size=0),
        dict(color="red"),
        dict(texture="../file"),
        dict(opacity=1.01),
        dict(visible=1),
        dict(offset=float("inf")),
        dict(path="sub.1.glow"),
    ],
)
def test_border_inputs_are_typed(bad):
    with pytest.raises(ValidationError):
        Border.model_validate(bad)


def test_unknown_native_fields_and_unsupported_displays_fail_closed():
    state = Workspace.start(Start(mode="create", recipe="druid"))
    row = edit(state, border=dict(color="#FFFFFF"))
    parts = dict(row["subRegions"])
    for extra in (
        {"custom": True},
        {"border_size": True},
        {"border_color": {1: 1, 2: 1, 3: 1, 4: 2}},
    ):
        with pytest.raises(AuraError):
            check_icon({**row, "subRegions": {**parts, len(parts): {**parts[len(parts)], **extra}}})
    blank = Workspace.start(Start(mode="create"))
    with pytest.raises(UnsupportedBehaviour):
        propose(
            blank,
            type="create",
            icons=[
                dict(
                    type="aura",
                    spell="druid/Rejuvenation",
                    unit="player",
                    display=dict(type="bar"),
                    border=dict(size=1),
                )
            ],
        )
    assert blank.empty and not blank.pending


def test_large_import_keeps_border_count_and_current_request_within_budget():
    state = Workspace.start(Start(mode="create", recipe="druid"))
    original = decode(state.export_paste())
    icon = original["d"]
    parts = dict(icon["subRegions"])
    for _ in range(24):
        parts[len(parts) + 1] = dict(type="subborder", border_edge="Square Full White")
    paste = encode({**original, "d": {**icon, "subRegions": parts}})
    imported = Workspace.start(Start(mode="edit", paste=paste))
    request = "Hide layer 17"
    prompt = ai.context(imported, request)
    assert len(prompt.encode()) <= ai.MAX_CONTEXT
    data = json.loads(prompt)
    assert data["request"] == request and data["icon"]["border_count"] == 24
    updated = edit(imported, border=dict(layer=17, visible=False))
    assert sum(part.get("border_visible") is False for part in updated["subRegions"].values()) == 1


def test_native_names_and_plain_language_discovery():
    for component in ("icon", "subregion"):
        assert catalogue.discover(component, "borderless")["matches"][0]["via"] == "border"
        for field, target in [
            ("border_size", "size"),
            ("border_edge", "texture"),
            ("border_ppscale", "pixel_perfect"),
            ("border_color", "color"),
        ]:
            assert catalogue.discover(component, field)["matches"][0]["via"] == "border." + target
        assert not catalogue.discover(component, "border", region="bar")["matches"][0]["writable"]


def test_plain_language_then_native_fields_then_hide_frame(pytestconfig):
    state = Workspace.start(Start(mode="create", recipe="druid"))
    live = pytestconfig.getoption("--m1-live")
    provider = ai.configured() if live else None
    if live:
        assert provider

    def request(text, border):
        prompt = ai.context(state, text)
        if provider:
            result = runner.run(provider.respond(prompt))
            ai.handle_reply(state, prompt, result.reply, result.hits)
            assert state.pending, result.reply.model_dump(exclude_none=True)
        else:
            propose(state, type="edit", target="root", border=border)
        return accept(state)["d"]

    with asyncio.Runner() as runner:
        one = request(
            "Give this icon a thin black outline around the outside, one pixel wide.",
            dict(size=1, color="#000000"),
        )
        [frame] = state.summary().borders
        assert frame.visible and frame.color == "#000000" and frame.size == 1
        two = request(
            "On subborder 1 set border_offset to 3, border_size to 2, border_ppscale true and border_color to #FF8000 with 50% opacity.",
            dict(layer=1, offset=3, size=2, pixel_perfect=True, color="#FF8000", opacity=0.5),
        )
        [frame] = state.summary().borders
        assert (
            frame.offset == 3
            and frame.size == 2
            and frame.pixel_perfect
            and frame.color == "#FF8000"
            and frame.opacity == 0.5
        )
        three = request(
            "Take that frame off again. Keep the artwork and everything else as it is.",
            dict(visible=False),
        )
        assert not state.summary().borders[0].visible
        assert equal({**one, "subRegions": three["subRegions"]}, three)
        assert equal({**two, "subRegions": three["subRegions"]}, three)


def test_unframed_icon_does_not_invent_a_border_or_a_skin(pytestconfig):
    state = Workspace.start(Start(mode="create", recipe="druid"))
    before = state.export_paste()
    prompt = ai.context(
        state,
        "The icon still has a rim. Is it an actual border you can turn off, or something else?",
    )
    assert json.loads(prompt)["icon"]["borders"] == []
    if pytestconfig.getoption("--m1-live"):
        provider = ai.configured()
        assert provider
        result = asyncio.run(provider.respond(prompt))
        ai.handle_reply(state, prompt, result.reply, result.hits)
        assert isinstance(result.reply, ai.Ask | ai.Explain)
        answer = state.messages[-1].text.lower()
        assert ("zoom" in answer or "crop" in answer) and ("skin" in answer or "masque" in answer)
    else:
        propose(state, type="edit", target="root", border=dict(visible=False))
        assert "Masque" in state.messages[-1].text and "Zoom" in state.messages[-1].text
    assert not state.pending and state.export_paste() == before


def test_unframed_group_then_explicit_artwork_crop(pytestconfig):
    paste = (Path(__file__).parents[1] / "examples/priest-tracker.txt").read_text().strip()
    state = Workspace.start(Start(mode="edit", paste=paste))
    prompt = ai.context(state, "I want a borderless look on all these icons")
    assert json.loads(prompt)["capabilities"]["icon_frames"] == {"icons": 5, "fa_border_layers": 0}
    if pytestconfig.getoption("--m1-live"):
        provider = ai.configured()
        assert provider
        with asyncio.Runner() as runner:
            result = runner.run(provider.respond(prompt))
            ai.handle_reply(state, prompt, result.reply, result.hits)
            assert not state.pending and state.export_paste() == paste
            assert any(
                word in state.messages[-1].text.lower()
                for word in ("crop", "zoom", "artwork", "skin")
            )
            prompt = ai.context(state, "Set zoom to 20% across the group to crop the icon borders")
            result = runner.run(provider.respond(prompt))
            ai.handle_reply(state, prompt, result.reply, result.hits)
    else:
        propose(state, type="style_all", border=dict(layer="all", visible=False))
        assert not state.pending and state.export_paste() == paste
        propose(state, type="style_all", native=dict(zoom=0.20))
    cropped = accept(state)
    for i, row in decode(paste)["c"].items():
        assert equal(cropped["c"][i], {**row, "zoom": 0.2})
