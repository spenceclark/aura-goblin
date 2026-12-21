"""Progress bars and standalone text stay on verified FA layouts across edits."""

import pytest
from pydantic import ValidationError

from aura_goblin.codec import decode, encode
from aura_goblin.cooldowns import Activation, EquipmentSlot, Item, ItemCount
from aura_goblin.document import inspect
from aura_goblin.editing import (
    AddAura,
    Arrange,
    CooldownShow,
    Countdown,
    Glow,
    Proposal,
    Reorder,
    Resize,
    SetActivation,
    SetDisplay,
    SetInventoryCount,
    SetLoad,
    SetProperties,
    TrackCooldown,
    TrackSpell,
    Visibility,
    check_icon_edit,
    verify_reexport,
)
from aura_goblin.regions import Bar, Text, describe_display, display_of
from aura_goblin.serialization import AuraError, equal
from aura_goblin.workspace import Decision, Navigate, Start, Workspace

POTION = Item(type="item", item_id=13446)
SLOT = EquipmentSlot(type="equipment_slot", slot=13)
BAR = Bar(type="bar", direction="vertical_inverse", progress="elapsed", color="#AcF034")
TEXT = Text(type="text", format="name", color="#209AF0", font_size=25)
LOAD = SetLoad(op="set_load", load={"combat": True, "mounted": False})


def aura(display=None):
    return TrackSpell(
        op="track_spell", spell="druid/Rejuvenation", unit="player", caster="mine", display=display
    )


def cooldown(display=None, show="cooldown", **source):
    return TrackCooldown(
        op="track_cooldown",
        display=display,
        show=show,
        **(source or {"spell": "paladin/Judgement"}),
    )


def style(display, target="root"):
    return SetDisplay(op="set_display", target=target, display=display)


def apply(state, *ops):
    state.propose(Proposal(base_revision=state.revision, operations=ops))
    state.decide(Decision(base_revision=state.revision, proposal_id=state.pending.id, accept=True))
    return decode(state.export_paste())


@pytest.mark.parametrize("display", [BAR, TEXT])
@pytest.mark.parametrize(
    "source", [None, {"spell": "paladin/Judgement"}, {"source": POTION}, {"source": SLOT}]
)
def test_create_and_reimport_native_presentations(display, source):
    state = Workspace.start(Start(mode="create"))
    track = cooldown(display, **source) if source else aura(display)
    row = apply(state, track, LOAD)["d"]
    assert display_of(row) == display
    assert describe_display(display) in state.latest[0]
    assert not {"cooldownSwipe", "cooldownEdge", "zoom", "cooldownTextDisabled"} & row.keys()
    assert row["conditions"] == {}
    if display == BAR:
        assert row["regionType"] == "aurabar"
        assert row["orientation"] == "VERTICAL_INVERSE" and row["inverse"] is True
        assert row["barColor"] == {1: 172 / 255, 2: 240 / 255, 3: 52 / 255, 4: 1}
        assert row["progressSource"] == {1: -1, 2: ""}
        assert row["subRegions"][2] == {"type": "subforeground"}
        assert (row["width"], row["height"]) == (15, 200)
    else:
        assert row["regionType"] == "text"
        assert row["fontSize"] == 25 and row["displayText"] == "%n"
        assert row["automaticWidth"] == "Fixed" and row["fixedWidth"] == row["width"] == 200
        assert row["subRegions"] == {1: {"type": "subbackground"}}
    paste = state.export_paste()
    state = Workspace.start(Start(mode="edit", paste=paste))
    assert state.summary().display == display and state.summary().properties == {}
    patch = display.__class__(type=display.type, color="#0000aa")
    update = style(patch)
    state.propose(Proposal(base_revision=0, operations=(update,)))
    state = Workspace.model_validate_json(state.model_dump_json())
    state.decide(Decision(base_revision=0, proposal_id=state.pending.id, accept=True))
    changed = decode(state.export_paste())["d"]
    key = "barColor" if display == BAR else "color"
    assert equal(changed, {**row, key: {1: 0, 2: 0, 3: 170 / 255, 4: 1}})
    assert state.summary().display == display.model_copy(update={"color": "#0000AA"})
    assert "#0000AA" in state.latest[0]
    state.navigate(Navigate(direction="undo", base_revision=1))
    assert state.export_paste() == paste
    state.navigate(Navigate(direction="redo", base_revision=2))
    assert equal(decode(state.export_paste())["d"], changed)
    with pytest.raises(AuraError):
        check_icon_edit(
            row,
            {**changed, "width": 340, **({"fixedWidth": 340} if display == TEXT else {})},
            (update,),
        )
    with pytest.raises(AuraError, match="approved value"):
        check_icon_edit(row, row, (update,))


def test_mixed_hud_arrangement_reimport_and_selected_member_resize():
    state = Workspace.start(Start(mode="create"))
    data = apply(
        state,
        aura(Bar(type="bar")),
        AddAura(
            op="add_aura",
            kind="cooldown",
            source=POTION,
            display=Text(type="text"),
            settings=(LOAD,),
        ),
        AddAura(op="add_aura", kind="cooldown", source=SLOT),
        Arrange(op="arrange", layout="row"),
    )
    members = data["c"]
    assert [members[i]["xOffset"] for i in (1, 2, 3)] == [0, 204, 332]
    assert [members[i]["regionType"] for i in (1, 2, 3)] == ["aurabar", "text", "icon"]
    assert members[2]["displayText"] == "%p" and members[2]["fontSize"] == 18
    assert members[1]["orientation"] == "HORIZONTAL" and not members[1]["inverse"]
    state = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    assert state.summary("node_3").load == LOAD.load
    updated = apply(
        state,
        style(Text(type="text", font_size=36), target="node_3"),
        Resize(op="resize", target="node_3", width=290, height=40),
    )
    assert equal(updated["d"], data["d"])
    assert equal(updated["c"][1], members[1]) and equal(updated["c"][3], members[3])
    assert equal(
        updated["c"][2],
        {**members[2], "fontSize": 36, "height": 40, "width": 290, "fixedWidth": 290},
    )
    resized = apply(state, Resize(op="resize", target="node_3", width=300, height=50))["c"][2]
    assert resized["fixedWidth"] == resized["width"] == 300


@pytest.mark.parametrize(
    "layout,positions",
    [
        ("row", [(0, 0), (132, 0), (340, 0)]),
        ("column", [(0, 0), (0, -39.5), (0, -70)]),
        ("grid", [(0, 0), (132, 0), (76, -47)]),
    ],
)
def test_mixed_hud_layout_uses_edge_gaps_for_lines_and_grids(layout, positions):
    state = Workspace.start(Start(mode="create"))
    rows = apply(
        state,
        aura(),
        AddAura(op="add_aura", kind="cooldown", source=POTION, display=Bar(type="bar")),
        AddAura(op="add_aura", kind="cooldown", source=SLOT, display=Text(type="text")),
        Arrange(op="arrange", layout=layout, spacing=8, columns=2),
    )["c"]
    assert [(row["width"], row["height"]) for row in rows.values()] == [
        (48, 48),
        (200, 15),
        (200, 30),
    ]
    assert [(row["xOffset"], row["yOffset"]) for row in rows.values()] == positions
    state = Workspace.model_validate_json(state.model_dump_json())
    state.propose(
        Proposal(
            base_revision=state.revision,
            operations=(Arrange(op="arrange", layout=layout, spacing=8, columns=2),),
        )
    )
    assert not state.pending


def test_reorder_mixed_hud_preserves_remembered_edge_spacing():
    state = Workspace.start(Start(mode="create"))
    before = apply(
        state,
        aura(),
        AddAura(op="add_aura", kind="cooldown", source=POTION, display=Bar(type="bar")),
        AddAura(op="add_aura", kind="cooldown", source=SLOT, display=Text(type="text")),
        Arrange(op="arrange", layout="row", spacing=8),
    )["c"]
    after = apply(state, Reorder(op="reorder", target="node_2", position=3))["c"]
    assert [row["uid"] for row in after.values()] == [before[i]["uid"] for i in (2, 3, 1)]
    assert [row["xOffset"] for row in after.values()] == [0, 208, 340]


@pytest.mark.parametrize("anchor,second", [("TOPLEFT", (66, -75)), ("BOTTOMRIGHT", (218, -42))])
def test_mixed_size_imports_keep_the_first_corner_anchor(anchor, second):
    state = Workspace.start(Start(mode="create"))
    data = apply(
        state,
        aura(),
        AddAura(op="add_aura", kind="cooldown", source=POTION, display=Bar(type="bar")),
    )
    members = {i: {**row, "selfPoint": anchor} for i, row in data["c"].items()}
    members[1].update(xOffset=10, yOffset=-19)
    paste = encode({**data, "c": members})
    for layout, axis, expected in zip(
        ("row", "column"), ("xOffset", "yOffset"), second, strict=True
    ):
        state = Workspace.start(Start(mode="edit", paste=paste))
        rows = apply(state, Arrange(op="arrange", layout=layout, spacing=8))["c"]
        assert equal(rows[1], members[1])
        assert rows[2][axis] == expected


@pytest.mark.parametrize(
    "anchor,second,third",
    [
        ("TOPLEFT", (66, -19), (38, -75)),
        ("BOTTOMRIGHT", (218, -19), (190, -42)),
    ],
)
def test_centered_grid_keeps_corner_anchor_and_uses_each_rows_height(anchor, second, third):
    state = Workspace.start(Start(mode="create"))
    data = apply(
        state,
        aura(),
        AddAura(op="add_aura", kind="cooldown", source=POTION, display=Bar(type="bar")),
        AddAura(op="add_aura", kind="cooldown", source=SLOT, display=Bar(type="bar")),
    )
    members = {i: {**row, "selfPoint": anchor} for i, row in data["c"].items()}
    members[1].update(xOffset=10, yOffset=-19)
    state = Workspace.start(Start(mode="edit", paste=encode({**data, "c": members})))
    rows = apply(
        state, Arrange(op="arrange", layout="grid", spacing=8, columns=2, alignment="center")
    )["c"]
    assert equal(rows[1], members[1])
    assert [(r["xOffset"], r["yOffset"]) for r in rows.values()] == [(10, -19), second, third]


def test_cooldown_filter_updates_and_style_changes_keep_the_bar_foreground():
    state = Workspace.start(Start(mode="create"))
    row = apply(state, cooldown(BAR, source=POTION))["d"]
    activation = Activation(filters=[ItemCount(type="item_count", item_id=13446, minimum=2)])
    updated = apply(
        state,
        SetActivation(op="set_activation", activation=activation),
        CooldownShow(op="set_cooldown_show", show="always"),
        style(Bar(type="bar", direction="horizontal", progress="remaining")),
    )["d"]
    assert updated["triggers"][2]["trigger"]["count"] == 2
    assert updated["triggers"]["activeTriggerMode"] == 1
    assert updated["orientation"] == "HORIZONTAL" and not updated["inverse"]
    assert equal(updated["barColor"], row["barColor"])
    assert equal(updated["subRegions"], row["subRegions"])
    assert state.summary().activation == activation
    removed = apply(state, SetActivation(op="set_activation", activation=None))["d"]
    assert 2 not in removed["triggers"]
    assert equal(removed["subRegions"], row["subRegions"])


def test_switch_generated_draft_and_preserve_identity_and_load():
    state = Workspace.start(Start(mode="create"))
    first = apply(state, aura(), LOAD)["d"]
    bar = apply(state, aura(BAR))["d"]
    text = apply(state, cooldown(TEXT, source=SLOT))["d"]
    last = apply(state, cooldown())["d"]
    for row, region in zip([bar, text, last], ["aurabar", "text", "icon"], strict=True):
        assert row["regionType"] == region
        assert row["uid"] == first["uid"] and row["yOffset"] == first["yOffset"]
        assert row["load"]["use_combat"] and not row["load"]["use_mounted"]
    state.navigate(Navigate(direction="undo", base_revision=4))
    assert equal(decode(state.export_paste())["d"], text)
    imported = Workspace.start(Start(mode="edit", paste=state.export_paste()))
    with pytest.raises(AuraError):
        imported.propose(Proposal(base_revision=0, operations=(aura(BAR),)))


@pytest.mark.parametrize(
    "field",
    [
        {"format": "%c"},
        {"format": "hello %n"},
        {"displayText": "%p"},
        {"color": "#123456|r"},
        {"color": "#00 0A1"},
        {"color": "#abc"},
        {"font_size": 5},
        {"font_size": 81},
        {"font_size": True},
    ],
)
def test_no_literals_custom_code_or_malformed_parameters(field):
    with pytest.raises(ValidationError):
        Text.model_validate({"type": "text", **field})


@pytest.mark.parametrize(
    "change",
    [
        style(TEXT),
        style(Bar(type="bar")),
        SetProperties(op="set_properties", properties={"zoom": 0.1}),
        SetInventoryCount(op="set_inventory_count", inventory_count=13446),
        Glow(op="set_expiry_glow", below_seconds=5),
        Countdown(op="set_countdown", size=18),
        Visibility(op="set_visibility", mode="always"),
        Visibility(op="set_visibility", mode="missing"),
    ],
)
def test_unsupported_combinations_are_refused_without_modifying_the_display(change):
    state = Workspace.start(Start(mode="create"))
    before = apply(state, aura(BAR))
    with pytest.raises(AuraError):
        state.propose(Proposal(base_revision=1, operations=(change,)))
    assert equal(decode(state.export_paste()), before) and not state.pending


@pytest.mark.parametrize(
    "display,change",
    [
        (TEXT, {"displayText": "%c"}),
        (TEXT, {"displayText": "%p remaining"}),
        (TEXT, {"fixedWidth": 300}),
        (TEXT, {"customText": "return 1"}),
        (BAR, {"orientation": "SIDEWAYS"}),
        (BAR, {"barColor": {1: 0, 2: 1, 3: 0, 4: 0.5}}),
        (BAR, {"progressSource": {1: 2, 2: "stacks"}}),
        (BAR, {"zoom": 0.25}),
    ],
)
def test_refuse_unrecognised_imports(display, change):
    state = Workspace.start(Start(mode="create"))
    data = apply(state, cooldown(display))
    paste = encode({**data, "d": {**data["d"], **change}})
    with pytest.raises(AuraError):
        Workspace.start(Start(mode="edit", paste=paste))


@pytest.mark.parametrize("display", [BAR, Text(type="text", format="remaining")])
def test_ready_without_time_cannot_show_progress(display):
    state = Workspace.start(Start(mode="create"))
    with pytest.raises(AuraError):
        state.propose(Proposal(base_revision=0, operations=(cooldown(display, show="ready"),)))
    name = apply(state, cooldown(TEXT, show="ready"))["d"]
    assert name["displayText"] == "%n"
    with pytest.raises(AuraError):
        state.propose(
            Proposal(base_revision=1, operations=(style(Text(type="text", format="remaining")),))
        )


def test_count_overlay_cannot_be_created_on_a_bar():
    with pytest.raises(ValidationError):
        cooldown(BAR, source=SLOT, inventory_count=13446)


@pytest.mark.parametrize(
    "display,defaults,patch",
    [
        (
            BAR,
            {
                "spark": False,
                "sparkHeight": 30,
                "barColor2": {1: 1, 2: 1, 3: 0, 4: 1},
                "useAdjustededMax": False,
                "zoom": 0,
            },
            Bar(type="bar", progress="remaining"),
        ),
        (
            Text(type="text"),
            {
                "displayText_format_p_format": "timed",
                "displayText_format_p_time_precision": 1,
                "displayText_format_p_time_mod_rate": True,
                "shadowYOffset": -1,
            },
            Text(type="text", format="name"),
        ),
    ],
)
def test_reexport_accepts_and_preserves_exact_native_defaults(display, defaults, patch):
    state = Workspace.start(Start(mode="create"))
    original = apply(state, aura(display))
    row = {**original["d"], "alpha": 1, "config": {}, **defaults}
    paste = encode({**original, "d": row})
    verify_reexport(inspect(state.export_paste()), inspect(paste))
    state = Workspace.start(Start(mode="edit", paste=paste))
    updated = apply(state, style(patch))["d"]
    assert all(equal(updated[key], row[key]) for key in (*defaults, "alpha", "config"))
    with pytest.raises(AuraError):
        Workspace.start(Start(mode="edit", paste=encode({**original, "d": {**row, "alpha": 0.6}})))
