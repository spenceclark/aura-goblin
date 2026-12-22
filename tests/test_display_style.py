"""Style edits for both FA bar renderers and standalone text."""

import asyncio
import json

import pytest
from pydantic import ValidationError

from aura_goblin import catalogue
from aura_goblin import inference as ai
from aura_goblin.codec import decode, encode
from aura_goblin.editing import SetDisplay, check_icon_edit
from aura_goblin.regions import Bar, Text
from aura_goblin.serialization import AuraError, equal
from aura_goblin.validation import UnsupportedBehaviour
from aura_goblin.workspace import Decision, Navigate, Start, Workspace


def commit(state):
    assert state.pending
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())["d"]


def change(state, design):
    reply = ai.Propose.model_validate(dict(base_revision=state.revision, design=design))
    ai.handle_reply(state, ai.context(state, "Style Rejuvenation or item 13446"), reply)
    return commit(state)


def create(kind, cooldown=False, **style):
    state = Workspace.start(Start(mode="create"))
    track = (
        dict(type="cooldown", source=dict(type="item", item_id=13446), show="always")
        if cooldown
        else dict(type="aura", spell="druid/Rejuvenation", unit="player")
    )
    row = change(
        state, dict(type="create", icons=[dict(**track, display=dict(type=kind, **style))])
    )
    return state, row


def edit(state, **patch):
    kind = state.summary().display.type
    return change(state, dict(type="edit", target="root", display=dict(type=kind, **patch)))


@pytest.mark.parametrize("cooldown", [True, False])
def test_bar_labels_are_independent_and_preserve_formatters(cooldown):
    state, original = create(
        "bar",
        cooldown,
        texture="Flat",
        background_color="#000011",
        background_opacity=0.25,
        color="#CCFF00",
        opacity=0.7,
        icon=True,
        icon_side="left",
        icon_color="#AAFF00",
        icon_zoom=0.2,
        time_text=dict(size=14, font="Arial Narrow", color="#FFEEDD"),
    )
    assert original["backgroundColor"][4] == 0.25 and original["barColor"][4] == 0.7
    assert (
        original["icon_side"] == "LEFT"
        and original["zoom"] == 0.2
        and original["textureSource"] == "LSM"
    )
    timer = original["subRegions"][3]
    assert timer["text_text"] == "%p" and timer["text_text_format_p_time_format"] == (
        -2 if cooldown else -3
    )
    second = edit(state, name_text=dict(visible=True, size=11, shadow_x=2), color="#FF0000")
    assert equal(timer, second["subRegions"][3])
    assert second["subRegions"][4]["text_text"] == "%n" and second["barColor"][4] == 0.7
    checkpoint = state.export_paste()
    state = Workspace.start(Start(mode="edit", paste=checkpoint))
    third = edit(
        state, time_text=dict(font="Morpheus", outline="NONE"), name_text=dict(visible=False)
    )
    assert equal(
        third["subRegions"][3], {**timer, "text_font": "Morpheus", "text_fontType": "None"}
    )
    assert equal(third["subRegions"][4], {**second["subRegions"][4], "text_visible": False})
    assert equal(third, {**second, "subRegions": third["subRegions"]})
    assert "hidden" in " ".join(state.latest) and "Client default" not in " ".join(state.latest)
    state.navigate(Navigate(base_revision=1, direction="undo"))
    assert state.export_paste() == checkpoint
    state.navigate(Navigate(base_revision=2, direction="redo"))
    assert equal(decode(state.export_paste())["d"], third)
    assert (
        json.loads(ai.context(state, "Change the timer"))["icon"]["display"]["time_text"]["font"]
        == "Morpheus"
    )


@pytest.mark.parametrize("cooldown,top", [(True, "LEFT"), (False, "RIGHT")])
def test_vertical_bar_uses_physical_positions(cooldown, top):
    state, row = create("bar", cooldown, direction="vertical_inverse", icon=True, icon_side="top")
    assert row["icon_side"] == top
    assert state.summary().display.icon_side == "top"
    other = edit(state, icon_side="bottom")
    assert other["icon_side"] != top and state.summary().display.icon_side == "bottom"
    with pytest.raises(UnsupportedBehaviour):
        edit(state, icon_side="left")


def test_gradient_spark_only_on_cooldowns():
    options = dict(
        gradient=True,
        gradient_orientation="VERTICAL",
        gradient_color="#112233",
        spark=True,
        spark_width=9,
        spark_height=31,
        spark_hidden="BOTH",
        spark_x=-3,
        spark_color="#00FF11",
    )
    state, row = create("bar", True, **options)
    assert (
        row["enableGradient"]
        and row["barColor2"][2] == 34 / 255
        and row["gradientOrientation"] == "VERTICAL"
    )
    assert (
        row["spark"]
        and row["sparkWidth"] == 9
        and row["sparkOffsetX"] == -3
        and row["sparkHidden"] == "BOTH"
    )
    off = edit(state, spark=False, gradient=False)
    assert equal(off, {**row, "spark": False, "enableGradient": False})
    with pytest.raises(UnsupportedBehaviour):
        edit(state, spark_height=41)
    assert equal(row, edit(state, spark=True, gradient=True))
    aura, plain = create("bar")
    limits = json.loads(ai.context(aura, "What effects can I use?"))["capabilities"][
        "display_limits"
    ]
    assert "gradients" in limits and "sparks" in limits
    assert (
        "display_limits"
        not in json.loads(ai.context(state, "What effects can I use?"))["capabilities"]
    )
    for patch in (
        dict(spark=True),
        dict(gradient=True),
        dict(name_text=dict(rotation="LEFT")),
        dict(icon_zoom=0.2),
    ):
        with pytest.raises(UnsupportedBehaviour):
            edit(aura, **patch)
        assert not aura.pending and equal(decode(aura.export_paste())["d"], plain)
    with pytest.raises(UnsupportedBehaviour):
        create("bar", **options)


@pytest.mark.parametrize("cooldown", [True, False])
def test_standalone_typography_keeps_content_and_duration(cooldown):
    state, original = create(
        "text",
        cooldown,
        format="remaining",
        opacity=0.6,
        alpha=0.85,
        font="Arial Narrow",
        outline="THICKOUTLINE",
        align="LEFT",
        wrap="Elide",
        shadow_color="#101020",
        shadow_x=2,
        shadow_y=-3,
        shadow_opacity=0.4,
        **({} if cooldown else dict(time_format="compact")),
    )
    assert original["displayText"] == "%p" and original["justify"] == "LEFT"
    assert original["shadowColor"][4] == 0.4 and original["wordWrap"] == "Elide"
    state = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    row = edit(state, font="Morpheus", outline="NONE", shadow_opacity=0, color="#FF0000")
    assert equal(
        row,
        {
            **original,
            "font": "Morpheus",
            "outline": "None",
            "color": {1: 1, 2: 0, 3: 0, 4: 0.6},
            "shadowColor": {**original["shadowColor"], 4: 0},
        },
    )
    if not cooldown:
        assert row["displayText_format_p_time_format"] == -3
        assert edit(state, time_format="seconds")["displayText_format_p_time_format"] == -2
    else:
        with pytest.raises(UnsupportedBehaviour):
            edit(state, time_format="compact")


@pytest.mark.parametrize(
    "patch",
    [
        dict(texture="../file"),
        dict(texture="|T"),
        dict(spark_width=0),
        dict(gradient_orientation="diagonal"),
        dict(icon_zoom=1.1),
        dict(name_text=dict(text="%c")),
        dict(time_text=dict(font="..\\file")),
        dict(background_opacity=True),
        dict(alpha=1.2),
    ],
)
def test_invalid_bar_values(patch):
    with pytest.raises(ValidationError):
        Bar.model_validate(dict(type="bar", **patch))


def test_template_rejects_injected_text_and_unapproved_changes():
    state, old = create("bar", time_text=dict(visible=True))
    current = decode(state.export_paste())
    parts = old["subRegions"]
    for extra in (
        {"text_text": "%c"},
        {"text_text_format_p_time_format": -2},
        {"custom": True},
        {"text_color": {1: 1, 2: 0, 3: 1, 4: True}},
    ):
        paste = encode({**current, "d": {**old, "subRegions": {**parts, 3: {**parts[3], **extra}}}})
        with pytest.raises(AuraError):
            Workspace.start(Start(mode="edit", paste=paste))
    updated = edit(state, texture="Flat")
    with pytest.raises(AuraError):
        check_icon_edit(
            old,
            {**updated, "alpha": 0.2},
            (SetDisplay(op="set_display", display=Bar(type="bar", texture="Flat")),),
        )
    with pytest.raises(ValidationError):
        Text(type="text", font="Fonts\\fake.ttf")


def test_discovery_reports_native_fields_and_renderer_limits():
    fields = catalogue.displays()["bar"]["fields"]
    assert fields["spark"]["source"] == "cooldown"
    assert fields["time_text"]["default"]["anchor"] == "RIGHT"
    for query, source, key in (
        ("sparkWidth", "cooldown", "spark_width"),
        ("backgroundColor", "aura", "background_color"),
        ("name_text", "aura", "name_text"),
        ("justify", "aura", "align"),
    ):
        result = catalogue.discover("display", query, selected=source)
        assert len(json.dumps(result).encode()) <= catalogue.MAX_LOOKUP
        assert any(m["writable"] and key in m.get("fields", {}) for m in result["matches"])
    for query in ("gradient", "spark"):
        assert not catalogue.discover("display", query, selected="aura", region="bar")["matches"][
            0
        ]["writable"]


@pytest.mark.parametrize("case", ["labels", "cooldown", "text", "unsupported"])
def test_appearance_conversation(case, pytestconfig):
    style = dict(time_format="compact") if case == "text" else {}
    state, before = create("text" if case == "text" else "bar", case == "cooldown", **style)
    request, patch = {
        "labels": (
            "Add the spell name on the left of this bar and its remaining time on the right. Make the background 25% opaque.",
            dict(
                name_text=dict(anchor="LEFT"),
                time_text=dict(anchor="RIGHT"),
                background_opacity=0.25,
            ),
        ),
        "cooldown": (
            "Set enableGradient true and barColor2 to #00FF00. Turn on spark and set sparkWidth 6.",
            dict(gradient=True, gradient_color="#00FF00", spark=True, spark_width=6),
        ),
        "text": (
            "Change the font to Arial Narrow with a thick outline and right-align it. Keep the current timer units.",
            dict(font="Arial Narrow", outline="THICKOUTLINE", align="RIGHT"),
        ),
        "unsupported": (
            "Give this buff bar a moving spark at the end of the fill.",
            dict(spark=True),
        ),
    }[case]
    if pytestconfig.getoption("--m1-live"):
        provider = ai.configured()
        assert provider
        prompt = ai.context(state, request)
        result = asyncio.run(provider.respond(prompt))
        ai.handle_reply(state, prompt, result.reply, result.hits)
        if case == "unsupported":
            assert isinstance(result.reply, ai.Ask | ai.Explain) and not state.pending
            return
        assert state.pending, result.reply.model_dump(exclude_none=True)
        row = commit(state)
    elif case == "unsupported":
        with pytest.raises(UnsupportedBehaviour):
            edit(state, **patch)
        return
    else:
        row = edit(state, **patch)
    assert equal(before["triggers"], row["triggers"])
    if case == "labels":
        assert row["backgroundColor"][4] == 0.25
        assert {
            p["text_text"]: p["anchor_point"]
            for p in row["subRegions"].values()
            if p["type"] == "subtext"
        } == {"%n": "LEFT", "%p": "RIGHT"}
    if case == "text":
        assert (
            row["font"] == "Arial Narrow"
            and row["outline"] == "THICKOUTLINE"
            and row["justify"] == "RIGHT"
        )
        assert row["displayText_format_p_time_format"] == -3
    if case == "cooldown":
        assert (
            row["enableGradient"]
            and row["barColor2"][2] == 1
            and row["spark"]
            and row["sparkWidth"] == 6
        )
