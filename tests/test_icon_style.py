"""Player intent and direct native fields share a reviewed appearance patch."""

import asyncio
import json
from pathlib import Path

import pytest
from pydantic import ValidationError

from aura_goblin import catalogue
from aura_goblin import inference as ai
from aura_goblin.codec import decode
from aura_goblin.editing import SetIconStyle, check_icon, check_icon_edit
from aura_goblin.icon_style import GlowStyle, IconStyle
from aura_goblin.serialization import AuraError, equal
from aura_goblin.validation import UnsupportedBehaviour
from aura_goblin.workspace import Decision, Navigate, Start, Workspace


def apply(state, design, text="Edit Rejuvenation", provider=None):
    prompt = ai.context(state, text)
    if provider:
        result = asyncio.run(provider.respond(prompt))
        ai.handle_reply(state, prompt, result.reply, result.hits)
        assert state.pending, result.reply.model_dump(exclude_none=True)
    else:
        reply = ai.Propose.model_validate(dict(base_revision=state.revision, design=design))
        ai.handle_reply(state, prompt, reply)
    assert state.pending
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


def edit(state, **fields):
    return apply(state, dict(type="edit", target="root", **fields))["d"]


def test_styled_aura_roundtrip_approval_and_independent_glows():
    state = Workspace.start(Start(mode="create"))
    first = apply(
        state,
        dict(
            type="create",
            icons=[
                dict(
                    type="aura",
                    spell="druid/Rejuvenation",
                    unit="player",
                    visibility="always",
                    glow_when_missing=True,
                    glow_style=dict(glowType="Proc", color="#123456", glowDuration=1.5),
                    countdown=dict(size=16),
                    border=dict(size=2),
                    icon_style=dict(
                        alpha=0.4,
                        keepAspectRatio=True,
                        displayIcon=135940,
                        color="#FF8000",
                        inverse=True,
                    ),
                )
            ],
        ),
    )["d"]
    assert first["color"] == {1: 1, 2: 128 / 255, 3: 0, 4: 1}
    assert first["iconSource"] == 0 and first["displayIcon"] == 135940 and first["alpha"] == 0.4
    assert first["keepAspectRatio"] and first["inverse"]
    assert "40%" in state.summary().description and "Proc" in state.summary().description
    state = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    checkpoint = state.export_paste()
    next_icon = edit(
        state,
        glow_below=5,
        glow_style=dict(
            target="expiry",
            glowType="Pixel",
            glowThickness=3,
            glowFrequency=-0.5,
            glowLines=6,
            glowBorder=True,
        ),
        icon_style=dict(displayIcon="auto"),
    )
    assert next_icon["iconSource"] == -1 and "displayIcon" not in next_icon
    assert equal(first["triggers"], next_icon["triggers"])
    expiry, missing = [v for v in next_icon["subRegions"].values() if v["type"] == "subglow"]
    assert expiry["glowType"] == "Pixel" and expiry["glowThickness"] == 3
    assert (
        missing["glowType"] == "Proc" and missing["glowDuration"] == 1.5 and missing["useGlowColor"]
    )
    assert missing["glowColor"][2] == 52 / 255
    assert state.summary().glow_styles["missing"].color == "#123456"
    info = json.loads(ai.context(state, "Change the missing glow"))["icon"]
    assert info["glow_styles"]["expiry"]["glowLines"] == 6
    assert info["icon_style"]["alpha"] == 0.4
    with pytest.raises(UnsupportedBehaviour):
        edit(state, glow_style=dict(color="#FFFFFF"))
    with pytest.raises(UnsupportedBehaviour):
        edit(state, glow_style=dict(target="both", glowThickness=2))
    state.navigate(Navigate(base_revision=state.revision, direction="undo"))
    assert state.export_paste() == checkpoint


@pytest.mark.parametrize(
    "kind,options",
    [
        ("buttonOverlay", dict(glowFrequency=1)),
        ("Proc", dict(glowDuration=2, glowScale=1.5)),
        ("ACShine", dict(glowLines=3, glowScale=0.5, glowFrequency=-1)),
        ("Pixel", dict(glowLength=9, glowThickness=2, glowXOffset=2, glowYOffset=-2)),
    ],
)
def test_glow_edits_preserve_conditions_and_other_layers(kind, options):
    state = Workspace.start(Start(mode="create", recipe="druid"))
    before = decode(state.export_paste())["d"]
    after = edit(state, glow_style=dict(glowType=kind, color="#FF00AA", **options))
    assert equal(before["conditions"], after["conditions"])
    for index, layer in before["subRegions"].items():
        actual = after["subRegions"][index]
        if layer["type"] == "subglow":
            assert actual["glowType"] == kind and all(actual[k] == v for k, v in options.items())
            with pytest.raises(AuraError):
                check_icon(
                    {
                        **after,
                        "subRegions": {**after["subRegions"], index: {**actual, "unknown": True}},
                    }
                )
        else:
            assert equal(layer, actual)
    reloaded = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    edit(reloaded, glow_style=dict(color="default"))
    assert reloaded.summary().glow_styles["expiry"].color == "default"


def test_group_style_keeps_individual_settings():
    state = Workspace.start(
        Start(
            mode="edit",
            paste=(Path(__file__).parents[1] / "examples/priest-tracker.txt").read_text().strip(),
        )
    )
    before = decode(state.export_paste())
    after = apply(state, dict(type="style_all", icon_style=dict(alpha=0.6, color="#00FF00")))
    assert equal(before["d"], after["d"])
    for index, child in after["c"].items():
        assert equal(child, {**before["c"][index], "alpha": 0.6, "color": {1: 0, 2: 1, 3: 0, 4: 1}})


def test_cooldown_artwork_and_inverse_independent_of_cooldown_state():
    state = Workspace.start(Start(mode="create"))
    first = apply(
        state,
        dict(
            type="create",
            icons=[
                dict(
                    type="cooldown",
                    source=dict(type="item", item_id=13446),
                    show="always",
                    inventory_count=13446,
                    grey_when="on_cooldown",
                    icon_style=dict(inverse=False, displayIcon=135940),
                )
            ],
        ),
        "Track item 13446",
    )["d"]
    assert first["inverse"] is False and first["displayIcon"] == 135940
    second = edit(state, icon_style=dict(color="#FF00FF"))
    assert equal(first["conditions"], second["conditions"]) and equal(
        first["triggers"], second["triggers"]
    )
    assert equal(first["subRegions"], second["subRegions"])
    with pytest.raises(AuraError):
        check_icon_edit(
            first,
            {**second, "alpha": 0.5},
            (SetIconStyle(op="set_icon_style", style=IconStyle(color="#FF00FF")),),
        )
    with pytest.raises(UnsupportedBehaviour):
        edit(state, glow_style=dict(glowType="Pixel"))
    for patch in (
        dict(alpha=True),
        dict(displayIcon="auto"),
        dict(color={1: True, 2: 0, 3: 0, 4: 1}),
    ):
        with pytest.raises(AuraError):
            check_icon({**second, **patch})


@pytest.mark.parametrize(
    "bad",
    [
        {},
        {"alpha": 1.1},
        {"displayIcon": 0},
        {"displayIcon": "Interface/path"},
        {"color": "red"},
        {"inverse": 1},
        {"color": "default"},
        {"custom": True},
    ],
)
def test_invalid_style(bad):
    with pytest.raises(ValidationError):
        IconStyle.model_validate(bad)


def test_discovery_and_glow_constraints():
    for component, field, mapping in (
        ("icon", "alpha", "icon_style.alpha"),
        ("icon", "displayIcon", "icon_style.displayIcon"),
        ("subregion", "glowThickness", "glow_style.glowThickness"),
    ):
        matches = catalogue.discover(component, field, selected="aura")["matches"]
        assert any(m.get("via") == mapping and m["writable"] for m in matches)
        assert not any(
            m["writable"] for m in catalogue.discover(component, field, region="bar")["matches"]
        )
    assert not catalogue.discover("subregion", "glowType", selected="cooldown")["matches"][0][
        "writable"
    ]
    for patch in (
        dict(glowType="unknown"),
        dict(glowLines=33),
        dict(target="both"),
        dict(glowThickness=13),
    ):
        with pytest.raises(ValidationError):
            GlowStyle.model_validate(patch)
    state = Workspace.start(Start(mode="create", recipe="druid"))
    with pytest.raises(UnsupportedBehaviour):
        edit(state, glow_style=dict(glowType="Proc", glowFrequency=1))
    with pytest.raises(UnsupportedBehaviour):
        edit(state, glow_below="clear", glow_style=dict(glowType="ACShine"))


@pytest.mark.parametrize("native", [False, True])
def test_player_and_native_appearance_requests(pytestconfig, native):
    live = pytestconfig.getoption("--m1-live")
    provider = ai.configured() if live else None
    if live:
        assert provider
    state = Workspace.start(Start(mode="create", recipe="druid"))
    before = decode(state.export_paste())["d"]
    if native:
        request = "Set keepAspectRatio true, inverse true and alpha 0.6. Make the expiry subglow glowType Pixel with glowThickness 3 and glowColor #FF0000."
        change = dict(
            icon_style=dict(keepAspectRatio=True, inverse=True, alpha=0.6),
            glow_style=dict(glowType="Pixel", glowThickness=3, color="#FF0000"),
        )
    else:
        request = "Make the whole display 60% opaque all the time. Make the glow it already has red, leaving the picture and timer alone."
        change = dict(icon_style=dict(alpha=0.6), glow_style=dict(color="#FF0000"))
    after = apply(state, dict(type="edit", target="root", **change), request, provider)["d"]
    assert after["alpha"] == 0.6 and after.get("color") == before.get("color")
    assert equal(before["conditions"], after["conditions"])
    glow = state.summary().glow_styles["expiry"]
    assert glow.color == "#FF0000"
    if native:
        assert (
            after["keepAspectRatio"]
            and after["inverse"]
            and glow.glowType == "Pixel"
            and glow.glowThickness == 3
        )
