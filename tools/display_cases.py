"""Pinned bar and text checks. Only trusted native routines and fixed test data run."""

from pathlib import Path
from typing import Any

from activation_cases import _function
from build_catalogue import declarations, fields, parse
from lupa.lua51 import LuaRuntime
from pins import source
from tree_sitter import Node

from aura_goblin.cooldowns import EquipmentSlot, Item
from aura_goblin.document import inspect
from aura_goblin.editing import (
    AddAura,
    Arrange,
    Proposal,
    SetConditions,
    SetDisplay,
    TrackCooldown,
    TrackSpell,
    _matches,
    verify_reexport,
)
from aura_goblin.groups import nodes
from aura_goblin.history import History, create_document
from aura_goblin.regions import Bar, Text, display_of
from aura_goblin.serialization import equal
from aura_goblin.text_style import TextStyle


def _timers(core: Node, prototypes: dict, fetch: bool) -> None:
    """Simulate readable, running timers with no frame, secret duration or UI dependencies."""
    duration = parse(source("DurationText", fetch))
    bar = parse(source("AuraBar", fetch))
    progress = fields(declarations(bar)["funcs"])["SetProgress"]
    symbols = fields(prototypes["Private.dynamic_texts"])
    lua = LuaRuntime(register_eval=False, register_builtins=False, max_memory=2 * 1024 * 1024)
    execute = lua.eval(b"""
        (function()
          local env = {
            string=string, type=type, tostring=tostring, tonumber=tonumber, math=math,
            GetTime=function() return 100 end, Private={dynamic_texts={}},
            issecretvalue=function() return false end, hasanysecretvalues=function() return false end
          }
          return function(s) return setfenv(assert(loadstring(s)),env)() end
        end)()
    """)
    remaining_text, name, remaining, elapsed = execute(
        b"\n".join(
            [
                _function(duration, "ReadableTimed"),
                _function(duration, "Private.ShouldHideDurationText"),
                _function(duration, "Private.UsesDurationText"),
                b"Private.dynamic_texts.p = " + symbols["p"].text,
                b"Private.dynamic_texts.n = " + symbols["n"].text,
                _function(core, "ReplaceValuePlaceHolders"),
                _function(core, "nextState"),
                _function(core, "HiddenText"),
                _function(core, "FormatStateValue"),
                _function(core, "ValueForSymbol"),
                _function(core, "Private.ReplacePlaceHolders"),
                _function(bar, "FrameTick"),
                b"local setProgress = " + progress.text,
                b"""
        local state = {show=true, progressType='timed', expirationTime=107, duration=10, name='Synthetic'}
        local region = {state=state}
        local function text(token) return Private.ReplacePlaceHolders(token,region,nil,false,{}) end
        local row = {duration=10, expirationTime=107, SetProgress=setProgress, UseNormalMask=function() end,
                     bar={SetValue=function(self,value) self.value=value end}}
        FrameTick(row)
        local remaining = row.bar.value
        row.inverseDirection = true
        FrameTick(row)
        return text('%p'), text('%n'), remaining, row.bar.value
        """,
            ]
        )
    )
    if remaining_text != "7" or name != "Synthetic" or remaining != 0.7 or round(elapsed, 6) != 0.3:
        raise RuntimeError(
            f"Unexpected timer outputs {remaining_text!r}, {name}, {remaining}, {elapsed}."
        )


def verify_displays(harness: Any, core: Node, prototypes: dict, fetch: bool) -> None:
    _timers(core, prototypes, fetch)
    # Modern aura visibility is distinct from the active trigger index.
    # FA does not allow another Modern trigger as the missing-source fallback.
    single = parse(source("SecretAuraSingle", fetch))
    lua = LuaRuntime(register_eval=False, register_builtins=False, max_memory=1024 * 1024)
    follow = lua.execute(_function(single, "Followable") + b"\nreturn Followable")
    for kind, allowed in (("secretAura", False), ("unit", True)):
        entry = lua.table_from({"triggers": {2: {"trigger": {"type": kind}}}}, recursive=True)
        assert follow(entry, 2) is allowed
    for filename in ("shield-and-15s-debuff-bars.txt", "shield-over-15s-debuff.txt"):
        sample = Path(__file__).resolve().parents[1] / "examples" / filename
        original = inspect(sample.read_text(encoding="ascii").strip())
        saved_pair = History.start(harness.check_import(original.paste)).current
        assert saved_pair.displays == original.displays
        for before, after in zip(nodes(original), nodes(saved_pair), strict=True):
            if before.id == "node_1":
                assert equal(before.data, after.data)
                continue
            assert _matches(after.data, before.data, "aurabar")
            assert display_of(before.data) == display_of(after.data)

    # Run FA's group ordering routine with synthetic frames. Frame levels
    # establish draw order, not mutual exclusion of the underlying triggers.
    levels = lua.execute(
        b"""
        local result={}
        local function SetFrameLevel(id,level) result[id]=level end
        local WeakAuras={GetData=function() return {regionType="aurabar"} end}
    """
        + _function(core, "FixGroupChildrenOrderImpl")
        + b"""
        FixGroupChildrenOrderImpl({id="group",controlledChildren={"lower","upper"}},0)
        return result
    """
    )
    assert levels["upper"] > levels["lower"]
    druid = dict(spell="druid/Rejuvenation", unit="player", caster="mine")
    fixed = Item(type="item", item_id=13446)
    slot = EquipmentSlot(type="equipment_slot", slot=13)
    for display, region, token in (
        (Bar(type="bar"), "aurabar", None),
        (Text(type="text", format="name"), "text", "%n"),
        (Text(type="text", format="remaining"), "text", "%p"),
    ):
        for operation in (
            TrackSpell(op="track_spell", **druid, display=display),
            TrackCooldown(
                op="track_cooldown", spell="paladin/Judgement", show="cooldown", display=display
            ),
            TrackCooldown(op="track_cooldown", source=fixed, show="cooldown", display=display),
            TrackCooldown(op="track_cooldown", source=slot, show="cooldown", display=display),
        ):
            doc = create_document(Proposal(base_revision=0, operations=(operation,)))
            saved = harness.check_import(doc.paste)
            harness.check_region(saved, region, token)
            verify_reexport(doc, History.start(saved).current)

    for surface in (
        Text(type="text", format="remaining"),
        Bar(type="bar", time_text=TextStyle(size=12)),
    ):
        bar_timer = isinstance(surface, Bar)
        target = "timer_color" if bar_timer else "text_color"
        rules = [
            dict(
                when="remaining_percent",
                op="<",
                value=value,
                effects=[dict(property=target, value=colour)],
            )
            for value, colour in ((50, "#FFFF00"), (20, "#FF0000"))
        ]
        if bar_timer:
            rules.append(
                dict(
                    when="remaining_percent",
                    op=">=",
                    value=75,
                    effects=[dict(property="timer_visible", value=False)],
                )
            )
        plan = Proposal(
            base_revision=0,
            operations=(
                TrackSpell(op="track_spell", **druid, display=surface),
                SetConditions.model_validate(dict(op="set_conditions", conditions=rules)),
            ),
        )
        doc = create_document(plan)
        saved = harness.check_import(doc.paste)
        harness.check_rules(saved)
        verify_reexport(doc, History.start(saved).current)

    for styled, is_cooldown in (
        (
            Bar(
                type="bar",
                texture="Blizzard",
                background_color="#223344",
                background_opacity=0.4,
                icon=True,
                icon_side="top",
                direction="vertical",
                name_text=TextStyle(size=13, anchor="TOP"),
                time_text=TextStyle(color="#FFFF00", anchor="BOTTOM"),
            ),
            False,
        ),
        (
            Bar(
                type="bar",
                gradient=True,
                gradient_color="#00FF00",
                gradient_orientation="VERTICAL",
                spark=True,
                spark_width=8,
                spark_height=24,
                spark_hidden="BOTH",
                icon=True,
                icon_side="left",
                name_text=TextStyle(visible=True),
                time_text=TextStyle(visible=True),
            ),
            True,
        ),
        (
            Text(
                type="text",
                font="Arial Narrow",
                outline="THICKOUTLINE",
                align="RIGHT",
                shadow_opacity=0.7,
                wrap="Elide",
                time_format="compact",
            ),
            False,
        ),
        (
            Text(
                type="text",
                font="Arial Narrow",
                outline="NONE",
                align="LEFT",
                shadow_x=2,
                opacity=0.8,
            ),
            True,
        ),
    ):
        op = (
            TrackCooldown(op="track_cooldown", source=fixed, show="cooldown", display=styled)
            if is_cooldown
            else TrackSpell(op="track_spell", **druid, display=styled)
        )
        doc = create_document(Proposal(base_revision=0, operations=(op,)))
        saved = harness.check_import(doc.paste)
        bar = isinstance(styled, Bar)
        harness.check_region(saved, "aurabar" if bar else "text", None if bar else "%p")
        verify_reexport(doc, History.start(saved).current)
    plan = Proposal(
        base_revision=0,
        operations=(
            TrackSpell(op="track_spell", **druid),
            AddAura(
                op="add_aura",
                kind="cooldown",
                source=fixed,
                show="cooldown",
                display=Bar(type="bar"),
            ),
            AddAura(op="add_aura", **druid, display=Text(type="text")),
            Arrange(op="arrange", layout="row"),
        ),
    )
    initial = create_document(plan)
    history = History.start(harness.check_import(initial.paste))
    original_icon = nodes(history.current)[1].data
    styles = (
        Bar(type="bar", direction="vertical_inverse", progress="elapsed", color="#22AAEE"),
        Text(type="text", format="name", font_size=24, color="#EE55FF"),
    )
    for index, style in enumerate(styles, 2):
        target = nodes(history.current)[index].id
        edit = SetDisplay(op="set_display", target=target, display=style)
        history = history.apply(Proposal(base_revision=history.revision, operations=(edit,)))
    saved = harness.check_import(history.current.paste)
    if harness.check_conversion(saved, True) != 2:
        raise RuntimeError("Modern regions in the mixed HUD did not validate.")
    imported = History.start(saved).current
    _, icon, bar, text = nodes(imported)
    if not equal(icon.data, original_icon):
        raise RuntimeError("Display edits changed a sibling icon.")
    if (display_of(bar.data), display_of(text.data)) != styles:
        raise RuntimeError("Mixed display appearance changed during import.")
    if imported.displays != initial.displays:
        raise RuntimeError("Mixed HUD member order changed.")
