"""Typed, copy-on-write edits for the first two standalone Modern icon recipes."""

from collections.abc import Callable, Mapping
from functools import cache
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import cooldowns
from .candidate import expiry_icon, moonfire, rejuvenation
from .codec import encode
from .compatibility import PACK, Recipe
from .document import Display, Document, inspect
from .paladin import countdown_text, judgement_icon, seal_icon
from .serialization import AuraError, MutableTable, Table, Value, equal
from .spells import AURA_RECIPES, CLASSES, check_ids, family
from .spells import resolve as resolve_spell
from .validation import NodeId, SpellKey


class _Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class _Operation(_Strict):
    # The session's stable display ID. "root" is the export's top display.
    target: NodeId = "root"


class Resize(_Operation):
    op: Literal["resize"]
    width: int = Field(gt=0, le=1024)
    height: int = Field(gt=0, le=1024)


class Offset(_Operation):
    op: Literal["set_screen_offset"]
    x: int
    y: int


DEFAULT_POSITION = Offset(op="set_screen_offset", x=0, y=-120)


class Glow(_Operation):
    op: Literal["set_expiry_glow"]
    below_seconds: int = Field(gt=0, le=3600)


type Mode = Literal["active", "missing", "always"]
SHOW: dict[Mode, str] = {
    "active": "showOnActive",
    "missing": "showOnMissing",
    "always": "showAlways",
}
VISIBILITY: dict[Mode, str] = {
    "active": "While active",
    "missing": "Only when missing",
    "always": "Grey when missing",
}


class Visibility(_Operation):
    op: Literal["set_visibility"]
    mode: Mode


class Caster(_Operation):
    op: Literal["set_caster"]
    caster: Literal["mine", "any"]


class Countdown(_Operation):
    op: Literal["set_countdown"]
    visible: bool = True
    size: int | None = Field(default=None, ge=6, le=80)


class Texts(_Operation):
    """Show or hide an icon's spell name text and its other labels, such as "YOU"."""

    op: Literal["set_texts"]
    name: bool | None = None
    label: bool | None = None


class WarningColor(_Operation):
    op: Literal["set_red_countdown"]
    below_seconds: int = Field(ge=0, le=3600)


class TrackSpell(_Operation):
    """Point a new icon at a catalog spell, or "id/<ID>" the player typed. New drafts only."""

    op: Literal["track_spell"]
    spell: SpellKey
    unit: Literal["player", "target"]
    caster: Literal["mine", "any"]


class TrackCooldown(_Operation):
    """Turn a new draft into a cooldown icon for a catalog spell or "id/<ID>". New drafts only."""

    op: Literal["track_cooldown"]
    spell: SpellKey
    show: cooldowns.Show


class CooldownShow(_Operation):
    """When a cooldown icon shows: while on cooldown, when ready or always."""

    op: Literal["set_cooldown_show"]
    show: cooldowns.Show


MemberEdit = Annotated[
    Resize | Glow | Countdown | Visibility | WarningColor, Field(discriminator="op")
]


class AddAura(_Operation):
    """Build a new icon inside the group, for a catalog key or "id/<ID>"."""

    op: Literal["add_aura"]
    spell: SpellKey
    kind: Literal["aura", "cooldown"] = "aura"
    unit: Literal["player", "target"] = "player"
    caster: Literal["mine", "any"] = "any"
    show: cooldowns.Show = "always"
    settings: tuple[MemberEdit, ...] = Field(default=(), max_length=5)


class Arrange(_Operation):
    """Line up the group's direct icon members in order, keeping the first one in place."""

    op: Literal["arrange"]
    layout: Literal["row", "column", "grid"]
    spacing: int = Field(default=4, ge=0, le=200)
    columns: int = Field(default=3, ge=2, le=12)


class Reorder(_Operation):
    """Move the target member to another place in the group's order (1 is first).

    Members trade screen places with the order, so a row or column keeps its shape.
    """

    op: Literal["reorder"]
    position: int = Field(ge=1, le=24)


class MakeCopy(_Operation):
    """Fresh names and UIDs for every display, so the import sits beside the original."""

    op: Literal["make_copy"]


type Operation = Annotated[
    Resize
    | Offset
    | Glow
    | Visibility
    | Caster
    | Countdown
    | WarningColor
    | Texts
    | TrackSpell
    | TrackCooldown
    | CooldownShow
    | AddAura
    | Arrange
    | Reorder
    | MakeCopy,
    Field(discriminator="op"),
]


MAX_MEMBERS = 24  # One group root and up to 23 icons.


class Proposal(_Strict):
    base_revision: int = Field(ge=0)
    # One operation per icon, five first-icon settings, position and layout.
    operations: tuple[Operation, ...] = Field(min_length=1, max_length=MAX_MEMBERS + 6)


def as_table(value: Value | None) -> Table:
    if not isinstance(value, Mapping):
        raise AuraError("Expected an icon table.")
    return value


# Recognised additions from the pinned addon defaults and 1.4.74 re-exports.
# These values are only used for comparison. Never rebuild the imported table.
_DEFAULTS: dict[str, Table] = {
    "icon": {
        "alpha": 1,
        "color": {1: 1, 2: 1, 3: 1, 4: 1},
        "authorOptions": {},
        "config": {},
        "adjustedMax": "",
        "adjustedMin": "",
        "useAdjustededMax": False,
        "useAdjustededMin": False,
        "cooldownSwipe": PACK.icon_defaults["cooldownSwipe"],
        "cooldownEdge": PACK.icon_defaults["cooldownEdge"],
        "cooldownTextDisabled": PACK.icon_defaults["cooldownTextDisabled"],
        "useCooldownModRate": PACK.icon_defaults["useCooldownModRate"],
        "frameStrata": 1,
        "zoom": 0,
        "desaturate": PACK.icon_defaults["desaturate"],
        "inverse": PACK.icon_defaults["inverse"],
        "keepAspectRatio": PACK.icon_defaults["keepAspectRatio"],
        "progressSource": {1: -1, 2: ""},
    },
    # The game adds empty choices on export, including class on class-less icons.
    "load": {k: {"multi": {}} for k in ("talent", "spec", "size", "class")},
    "trigger": {
        "event": "Health",
        "subeventSuffix": "_CAST_START",
        "subeventPrefix": "SPELL",
        "spellIds": {},
        "names": {},
        "useExactSpellId": True,
    },
    "blizzardAuraDisplay": {"actionSounds": True},
    "animationPhase": {"easeStrength": 3, "duration_type": "seconds", "easeType": "none"},
    "subglow": {
        "glowFrequency": 0.25,
        "useGlowColor": False,
        "glowLength": 10,
        "glowYOffset": 0,
        "glowColor": {1: 1, 2: 1, 3: 1, 4: 1},
        "glowXOffset": 0,
        "glowDuration": 1,
        "glowScale": 1,
        "glowThickness": 1,
        "glowLines": 8,
        "glowBorder": False,
    },
    "subtext": {
        "text_shadowXOffset": 0,
        "text_shadowYOffset": 0,
        "text_alpha": 1,
        "text_shadowColor": {1: 0, 2: 0, 3: 0, 4: 1},
        "text_wordWrap": "WordWrap",
        "text_text_format_p_time_mod_rate": True,
        "text_text_format_p_time_legacy_floor": False,
        "text_fixedWidth": 64,
        "rotateText": "NONE",
        "anchorXOffset": 0,
        "anchorYOffset": 0,
        "text_text_format_n_format": "none",
    },
}


def _matches(actual: Table, expected: Table, section: str) -> bool:
    if not expected.keys() <= actual.keys():
        return False
    for key, value in actual.items():
        if key not in expected:
            defaults = _DEFAULTS.get(section, {})
            if key not in defaults or not equal(value, defaults[key]):
                return False
            continue
        wanted = expected[key]
        if isinstance(wanted, Mapping) and isinstance(value, Mapping):
            child = str(key)
            if section == "animation":
                child = "animationPhase"
            elif section == "subRegions":
                child = str(wanted["type"])
            if not _matches(value, wanted, child):
                return False
        elif not equal(value, wanted):
            return False
    return True


def _condition(index: int, seconds: int | float, *, red: bool = False) -> Table:
    return {
        "check": {"trigger": 1, "variable": "faAuraRemaining", "op": "<", "value": seconds},
        "changes": {
            1: {"property": f"sub.{index}.text_color", "value": {1: 1, 2: 0, 3: 0, 4: 1}}
            if red
            else {"property": f"sub.{index}.glow", "value": True}
        },
    }


def _glow_index(regions: Table) -> int | None:
    for i in range(1, len(regions) + 1):
        if as_table(regions.get(i)).get("type") == "subglow":
            return i
    return None


_GREY: Table = {
    "check": {"trigger": 1, "variable": "faAuraActive", "value": 0},
    "changes": {1: {"property": "desaturate", "value": True}},
}


def trigger_of(icon: Table) -> Table:
    return as_table(as_table(as_table(icon.get("triggers")).get(1)).get("trigger"))


def visibility(icon: Table) -> Mode:
    saved = trigger_of(icon).get("secretShowOn")
    for mode, value in SHOW.items():
        if saved == value:
            return mode
    raise AuraError("Unsupported visibility mode.")


def _timer_index(regions: Table) -> int | None:
    return next(
        (
            i
            for i in range(1, len(regions) + 1)
            if as_table(regions.get(i)).get("text_text") == "%p"
        ),
        None,
    )


def text_indices(regions: Table, kind: Literal["name", "label"]) -> list[int]:
    """Text elements other than the countdown: the spell name (%n) or any other label."""
    found: list[int] = []
    for index in range(1, len(regions) + 1):
        region = as_table(regions.get(index))
        text = region.get("text_text")
        if region.get("type") != "subtext" or not isinstance(text, str) or text == "%p":
            continue
        if ("%n" in text) == (kind == "name"):
            found.append(index)
    return found


def text_shown(icon: Table, kind: Literal["name", "label"]) -> bool | None:
    """Whether the icon shows that kind of text; None when it has none."""
    regions = as_table(icon.get("subRegions"))
    found = text_indices(regions, kind)
    if not found:
        return None
    return any(as_table(regions[i]).get("text_visible") is True for i in found)


def timer_size(icon: Table) -> int | None:
    regions = as_table(icon["subRegions"])
    index = _timer_index(regions)
    if index is None:
        return None
    timer = as_table(regions[index])
    size = timer.get("text_fontSize")
    if type(size) is not int or not 6 <= size <= 80 or type(timer.get("text_visible")) is not bool:
        raise AuraError("Unsupported countdown text.")
    return size if timer["text_visible"] else None


def effects(icon: Table) -> tuple[int | float | None, int | float | None]:
    regions = as_table(icon["subRegions"])
    glow = _glow_index(regions)
    timer = _timer_index(regions)
    conditions = as_table(icon["conditions"])
    late = red = None
    grey = False
    for i in range(1, len(conditions) + 1):
        rule = as_table(conditions.get(i))
        if equal(rule, _GREY) and not grey:
            grey = True
            continue
        seconds = as_table(rule.get("check")).get("value")
        if isinstance(seconds, bool) or not isinstance(seconds, int | float) or seconds <= 0:
            raise AuraError("Invalid time threshold.")
        if glow and late is None and equal(rule, _condition(glow, seconds)):
            late = seconds
        elif (
            timer
            and red is None
            and timer_size(icon)
            and equal(rule, _condition(timer, seconds, red=True))
        ):
            red = seconds
        else:
            raise AuraError("Unknown or duplicate icon condition.")
    if grey != (visibility(icon) == "always"):
        raise AuraError("Expected a grey reminder only in always-visible mode.")
    return late, red


@cache
def _templates() -> tuple[tuple[Recipe, Table], ...]:
    makers: tuple[tuple[Recipe, Callable[[], str]], ...] = (
        ("druid", rejuvenation),
        ("seal", seal_icon),
        ("moonfire", moonfire),
        ("judgement", judgement_icon),
    )
    return tuple((recipe, as_table(inspect(make()).original["d"])) for recipe, make in makers)


def _spell_template(icon: Table) -> Table | None:
    """The any-spell layout rebuilt from the icon's own spell IDs, unit, caster and class."""
    trigger = trigger_of(icon)
    stored = trigger.get("auraspellids")
    if not isinstance(stored, Mapping):
        return None
    values = [stored.get(i) for i in range(1, len(stored) + 1)]
    if not all(isinstance(v, str) and v.isdigit() and v == str(int(v)) for v in values):
        return None
    ids = tuple(int(str(v)) for v in values)
    load = as_table(icon.get("load"))
    player_class: str | None = None
    if load.get("use_class") is True:
        single = as_table(load.get("class")).get("single")
        if single not in CLASSES:
            return None
        player_class = str(single)
    try:
        check_ids(ids)
        made = expiry_icon(
            "spell",
            player_class,
            ids,
            own_only="nativeFilters" in trigger,
            target=trigger.get("unit") == "target",
        )
    except AuraError:
        return None
    return as_table(inspect(made).original["d"])


def never_load(icon: Table) -> bool:
    """FA's Never load toggle disables an icon in game without changing its settings."""
    value = as_table(icon.get("load")).get("use_never", False)
    if type(value) is not bool:
        raise AuraError("Unsupported load settings.")
    return value


def validate_icon(doc: Document) -> Table:
    if len(doc.displays) != 1 or doc.displays[0].region != "icon" or not doc.displays[0].uid:
        raise AuraError("Select a standalone icon with a UID. Groups are inspection-only.")
    if doc.addon_version not in PACK.accepted or set(doc.original) != {"d", "s", "m", "v"}:
        raise AuraError("Unrecognised export metadata. This document is inspection-only.")
    return check_icon(as_table(doc.original["d"]))


def check_icon(icon: Table) -> Table:
    """Match a recipe template. A group member may also carry its parent link."""
    recipe_of(icon)
    return icon


def recipe_of(icon: Table) -> Recipe:
    """The tested recipe this icon matches, or an error."""
    if "parent" in icon:
        if not isinstance(icon["parent"], str):
            raise AuraError("Invalid parent link.")
        return recipe_of({key: value for key, value in icon.items() if key != "parent"})
    _check_place(icon)
    if cooldowns.is_cooldown(icon):
        return _cooldown_recipe(icon)
    regions = as_table(icon.get("subRegions"))
    conditions = as_table(icon.get("conditions"))
    if len(regions) > 5 or len(conditions) > 3:
        raise AuraError("Additional elements or conditions require review.")
    index = _glow_index(regions)
    timer = _timer_index(regions)
    effects(icon)
    never_load(icon)
    trigger = trigger_of(icon)
    candidates = list(_templates())
    derived = _spell_template(icon)
    if derived is not None:
        candidates.append(("spell", derived))
    for recipe, template in candidates:
        base = as_table(template["subRegions"])
        parts = [item for item in base.values() if as_table(item)["type"] != "subglow"]
        if timer is not None:
            timer_size(icon)
            actual = as_table(regions[timer])
            custom: Table = {
                **countdown_text(),
                "text_fontSize": actual["text_fontSize"],
                "text_visible": actual["text_visible"],
            }
            if len(parts) == 1:
                parts.append(custom)
            else:
                parts[1] = custom
        if index is not None:
            parts.insert(index - 1, {"type": "subglow", "glow": False, "glowType": "buttonOverlay"})
        expected: MutableTable = dict(template)
        if timer:
            expected["cooldownTextDisabled"] = True
        tr: MutableTable = dict(trigger_of(template))
        tr["secretShowOn"] = SHOW[visibility(icon)]
        if tr["unit"] == "target" and "nativeFilters" not in trigger:
            tr.pop("nativeFilters", None)
        expected["triggers"] = {1: {"trigger": tr, "untrigger": {}}, "activeTriggerMode": 1}
        for key in ("uid", "id", "width", "height", "xOffset", "yOffset"):
            expected[key] = icon[key]
        expected["conditions"] = conditions
        if "use_never" in as_table(icon.get("load")):
            expected["load"] = {**as_table(template["load"]), "use_never": never_load(icon)}
        # Name and label texts may be shown or hidden (set_texts); nothing else about them.
        for i, part in enumerate(parts, 1):
            seen = regions.get(i)
            if not isinstance(seen, Mapping):
                continue
            if (
                as_table(part).get("type") == "subtext"
                and as_table(part).get("text_text") != "%p"
                and seen.get("text_text") == as_table(part).get("text_text")
                and isinstance(seen.get("text_visible"), bool)
            ):
                parts[i - 1] = {**as_table(part), "text_visible": seen["text_visible"]}
        expected["subRegions"] = dict(enumerate(parts, 1))
        if _matches(icon, expected, "icon"):
            return recipe
    raise AuraError(
        "Only icons built from the tested buff and debuff layout are editable. Custom or unknown settings require review."
    )


def _check_place(icon: Table) -> None:
    for field in ("width", "height", "xOffset", "yOffset"):
        number = icon.get(field)
        if isinstance(number, bool) or not isinstance(number, int | float):
            raise AuraError("Invalid icon dimensions or position.")
        if field in ("width", "height") and number <= 0:
            raise AuraError("Icon dimensions must be positive.")


def _cooldown_recipe(icon: Table) -> Recipe:
    never_load(icon)
    template = cooldowns.template(icon)
    if template is not None:
        expected: MutableTable = dict(template)
        for key in ("uid", "id", "width", "height", "xOffset", "yOffset"):
            expected[key] = icon[key]
        if "use_never" in as_table(icon.get("load")):
            expected["load"] = {**as_table(template["load"]), "use_never": never_load(icon)}
        if _matches(icon, expected, "icon"):
            return "cooldown"
    raise AuraError(
        "Only cooldown icons built from the tested layout are editable. Custom or unknown settings require review."
    )


def glow_threshold(icon: Table) -> int | float | None:
    return effects(icon)[0]


def caster_label(icon: Table) -> str:
    return "Mine only" if trigger_of(icon).get("nativeFilters") else "Any caster"


def timer_label(icon: Table) -> str:
    size = timer_size(icon)
    if size:
        return f"{size} px"
    return "Off" if icon.get("cooldownTextDisabled") else "Client default"


def verify_reexport(before: Document, after: Document) -> None:
    """Allow known addon defaults while preserving every original icon field."""
    changes = review(before, after)
    if changes:
        raise AuraError(" ".join(changes))
    if not _matches(as_table(after.original["d"]), as_table(before.original["d"]), "icon"):
        raise AuraError("Icon fields differ beyond recognized addon defaults.")


def review(before: Document, after: Document) -> tuple[str, ...]:
    """Report only verified settings, without interpolating imported strings."""
    old, new = validate_icon(before), validate_icon(after)
    if not same_displays(before, after):
        raise AuraError("Cannot compare different icons.")
    return compare_icons(old, new)


def same_displays(before: Document, after: Document) -> bool:
    """Same displays, allowing a generated name to follow the tracked spell."""
    return [_generated(d) for d in before.displays] == [_generated(d) for d in after.displays]


def _generated(display: Display) -> Display:
    """Names this tool generates for new icons may change with the tracked spell."""
    if display.name.endswith(" • AuraGoblin") or display.name.startswith("AuraGoblin - "):
        return display.model_copy(update={"name": "• AuraGoblin"})
    return display


def _tracked(icon: Table) -> str:
    trigger = trigger_of(icon)
    stored = as_table(trigger.get("auraspellids"))
    ids = tuple(int(str(v)) for v in stored.values())
    known = family(ids)
    label = known.label if known else "spell " + ", ".join(str(i) for i in ids[:3])
    return label + (" on your target" if trigger.get("unit") == "target" else " on yourself")


def _place_changes(old: Table, new: Table) -> list[str]:
    changes: list[str] = []
    for label, a, b in (("Size", "width", "height"), ("Screen offset", "xOffset", "yOffset")):
        if (old[a], old[b]) != (new[a], new[b]):
            changes.append(f"{label} changed from ({old[a]}, {old[b]}) to ({new[a]}, {new[b]}).")
    if never_load(old) != never_load(new):
        changes.append("Never load switched " + ("on." if never_load(new) else "off."))
    return changes


def _compare_cooldowns(old: Table, new: Table) -> tuple[str, ...]:
    changes: list[str] = []
    if not cooldowns.is_cooldown(old) or cooldowns.spell_id(old) != cooldowns.spell_id(new):
        changes.append(f"Now shows the cooldown of {cooldowns.label(new)}.")
    if not cooldowns.is_cooldown(old) or cooldowns.show(old) != cooldowns.show(new):
        changes.append(f"Shows: {cooldowns.SHOW_LABEL[cooldowns.show(new)]}.")
    return tuple(changes + _place_changes(old, new))


def compare_icons(old: Table, new: Table) -> tuple[str, ...]:
    if cooldowns.is_cooldown(new):
        return _compare_cooldowns(old, new)
    if cooldowns.is_cooldown(old):
        return (f"Now tracks {_tracked(new)}.", *_place_changes(old, new))
    changes: list[str] = []
    if not equal(
        trigger_of(old).get("auraspellids", {}), trigger_of(new).get("auraspellids", {})
    ) or (trigger_of(old).get("unit") != trigger_of(new).get("unit")):
        changes.append(f"Now tracks {_tracked(new)}.")
    for label, a, b in (("Size", "width", "height"), ("Screen offset", "xOffset", "yOffset")):
        if (old[a], old[b]) != (new[a], new[b]):
            changes.append(f"{label} changed from ({old[a]}, {old[b]}) to ({new[a]}, {new[b]}).")
    start, end = glow_threshold(old), glow_threshold(new)
    if start != end:
        if end is None:
            changes.append("Removed the expiry glow.")
        elif start is None:
            changes.append(f"Added a glow below {end} seconds.")
        else:
            changes.append(f"Glow threshold changed from {start} to {end} seconds.")
    for label, left, right in (
        ("Visibility", VISIBILITY[visibility(old)], VISIBILITY[visibility(new)]),
        ("Caster", caster_label(old), caster_label(new)),
        ("Countdown", timer_label(old), timer_label(new)),
        ("Red countdown", effects(old)[1], effects(new)[1]),
        ("Name text", text_shown(old, "name"), text_shown(new, "name")),
        ("Label text", text_shown(old, "label"), text_shown(new, "label")),
    ):
        if left != right:
            if label in ("Name text", "Label text") and isinstance(right, bool):
                what = "spell name text" if label == "Name text" else "text label"
                changes.append(f"{'Shows' if right else 'Hid'} the {what}.")
            elif label == "Red countdown":
                changes.append(
                    f"Countdown turns red below {right} seconds."
                    if right
                    else "Removed red countdown warning."
                )
            else:
                changes.append(f"{label} changed from {left} to {right}.")
    if never_load(old) != never_load(new):
        changes.append("Never load switched " + ("on." if never_load(new) else "off."))
    if changes and visibility(new) == "missing":
        changes.append("Countdown and expiry glow are inactive in missing-only mode.")
    return tuple(changes)


def edit_icon(source: Table, operations: tuple[Operation, ...]) -> MutableTable:
    """Apply recipe operations to a validated icon table. Targets are resolved by the caller."""
    icon = dict(source)
    if len({op.op for op in operations}) != len(operations):
        raise AuraError("Specify each edit only once per turn.")
    switch = next((op for op in operations if isinstance(op, TrackCooldown)), None)
    if switch or (
        recipe_of(source) == "cooldown" and not any(isinstance(op, TrackSpell) for op in operations)
    ):
        return _edit_cooldown(source, operations, switch)
    if any(isinstance(op, CooldownShow) for op in operations):
        raise AuraError("Cooldown visibility requires a cooldown icon.")
    regions = dict(as_table(icon["subRegions"]))
    late, red = effects(icon) if recipe_of(source) != "cooldown" else (None, None)
    trigger = dict(trigger_of(icon))
    timer_op = next((op for op in operations if isinstance(op, Countdown)), None)
    # Switching the tracked spell comes first, so the other settings apply to the new icon.
    for op in sorted(operations, key=lambda op: not isinstance(op, TrackSpell)):
        if isinstance(op, Resize):
            icon["width"], icon["height"] = op.width, op.height
        elif isinstance(op, Offset):
            icon["xOffset"], icon["yOffset"] = op.x, op.y
        elif isinstance(op, Visibility):
            trigger["secretShowOn"] = SHOW[op.mode]
        elif isinstance(op, TrackSpell):
            made = aura_layout(op.spell, op.unit, op.caster)
            if full_switch(source, op):
                # Another template: start from the spell layout at the same size and place.
                icon = {**made, **{k: source[k] for k in KEPT_ON_SWITCH}}
                regions = dict(as_table(icon["subRegions"]))
                late, red = effects(icon)
            fresh = dict(trigger_of(made))
            if not full_switch(source, op):
                fresh["secretShowOn"] = trigger.get("secretShowOn", "showOnActive")
            trigger = fresh
            icon["load"] = {**as_table(made["load"])}
            if "use_never" in as_table(source.get("load")):
                icon["load"] = {**as_table(icon["load"]), "use_never": never_load(source)}
            icon["id"] = made["id"]
        elif isinstance(op, Caster):
            if trigger["unit"] != "target" and recipe_of(source) not in ("druid", "spell"):
                raise AuraError("Caster selection is only available on target debuffs.")
            if op.caster == "mine":
                trigger["nativeFilters"] = {"PLAYER": True}
            else:
                trigger.pop("nativeFilters", None)
        elif isinstance(op, Glow):
            late = op.below_seconds
            if not _glow_index(regions):
                regions[len(regions) + 1] = {
                    "type": "subglow",
                    "glow": False,
                    "glowType": "buttonOverlay",
                }
        elif isinstance(op, WarningColor):
            red = op.below_seconds or None
    entries = as_table(icon["triggers"])
    icon["triggers"] = {**entries, 1: {**as_table(entries[1]), "trigger": trigger}}
    if visibility(icon) == "missing" and (
        any(
            isinstance(op, Glow) or (isinstance(op, WarningColor) and op.below_seconds)
            for op in operations
        )
        or (timer_op and timer_op.visible)
    ):
        raise AuraError(
            "A missing buff has no remaining time. Choose grey when missing for an active countdown or glow."
        )
    timer = _timer_index(regions)
    if timer_op or red:
        if timer_op and not timer_op.visible:
            if any(isinstance(op, WarningColor) and op.below_seconds for op in operations):
                raise AuraError("Show the countdown to use a red warning.")
            red = None
        if timer is None:
            timer = len(regions) + 1
            regions[timer] = countdown_text()
        text = dict(as_table(regions[timer]))
        text["text_visible"] = timer_op.visible if timer_op else True
        if timer_op and timer_op.size:
            text["text_fontSize"] = timer_op.size
        regions[timer] = text
        icon["cooldownTextDisabled"] = True
    for op in operations:
        if isinstance(op, Texts):
            for kind, show in (("name", op.name), ("label", op.label)):
                if show is None:
                    continue
                found = text_indices(regions, kind)  # type: ignore[arg-type]
                if not found:
                    raise AuraError(
                        "This icon has no spell name text."
                        if kind == "name"
                        else "This icon has no text label besides the countdown and name."
                    )
                for index in found:
                    regions[index] = {**as_table(regions[index]), "text_visible": show}
    icon["subRegions"] = regions
    if any(isinstance(op, Glow | Visibility | Countdown | WarningColor) for op in operations):
        rules: list[Table] = []
        glow = _glow_index(regions)
        if late and glow:
            rules.append(_condition(glow, late))
        if red and timer:
            rules.append(_condition(timer, red, red=True))
        if visibility(icon) == "always":
            rules.append(_GREY)
        icon["conditions"] = dict(enumerate(rules, 1))
    return icon


def _edit_cooldown(
    source: Table, operations: tuple[Operation, ...], switch: TrackCooldown | None
) -> MutableTable:
    icon = dict(source)
    show = switch.show if switch else cooldowns.show(source)
    if switch:
        label, player_class, ids = resolve_spell(switch.spell)
        made = as_table(
            inspect(cooldowns.cooldown_icon(label, player_class, ids, show)).original["d"]
        )
        icon = {**made, **{k: source[k] for k in KEPT_ON_SWITCH}}
        if "use_never" in as_table(source.get("load")):
            icon["load"] = {**as_table(icon["load"]), "use_never": never_load(source)}
    for op in operations:
        if isinstance(op, Resize):
            icon["width"], icon["height"] = op.width, op.height
        elif isinstance(op, Offset):
            icon["xOffset"], icon["yOffset"] = op.x, op.y
        elif isinstance(op, CooldownShow):
            show = op.show
        elif not isinstance(op, TrackCooldown):
            raise AuraError(
                "Cooldown icons support size, position and when to show (on cooldown, when ready or always) for now."
            )
    trigger = {**trigger_of(icon), "genericShowOn": cooldowns.SHOW[show]}
    entries = as_table(icon["triggers"])
    icon["triggers"] = {**entries, 1: {**as_table(entries[1]), "trigger": trigger}}
    return icon


EXPIRY_LAYOUT: tuple[Recipe, ...] = ("druid", "moonfire", "spell")


def aura_layout(spell: str, unit: str, caster: str) -> Table:
    """The icon table for tracking a catalog spell's aura, or "id/<ID>" exactly."""
    if AURA_RECIPES.get(spell) == "judgement":
        if unit != "target":
            raise AuraError(
                "Judgement leaves debuffs on your target, not a buff on you. Track those"
                " debuffs on your target, or Judgement's cooldown."
            )
        made = dict(as_table(inspect(judgement_icon()).original["d"]))
        if caster == "any":
            trigger = {k: v for k, v in trigger_of(made).items() if k != "nativeFilters"}
            entries = as_table(made["triggers"])
            made["triggers"] = {**entries, 1: {**as_table(entries[1]), "trigger": trigger}}
        return made
    label, player_class, ids = resolve_spell(spell)
    paste = expiry_icon(
        label, player_class, ids, own_only=caster == "mine", target=unit == "target"
    )
    return as_table(inspect(paste).original["d"])


def full_switch(source: Table, op: Operation) -> bool:
    """Whether tracking this spell replaces the whole layout rather than the trigger."""
    return isinstance(op, TrackSpell) and (
        recipe_of(source) not in EXPIRY_LAYOUT or op.spell in AURA_RECIPES
    )


KEPT_ON_SWITCH = ("uid", "width", "height", "xOffset", "yOffset")


def check_icon_edit(original: Table, updated: Table, operations: tuple[Operation, ...]) -> None:
    """Only the keys each approved operation owns may differ. Existing elements stay intact."""
    check_icon(updated)
    allowed: set[str] = set()
    for operation in operations:
        allowed.update(
            {
                "resize": ("width", "height"),
                "set_screen_offset": ("xOffset", "yOffset"),
                "set_expiry_glow": ("conditions", "subRegions"),
                "set_visibility": ("conditions", "triggers"),
                "set_caster": ("triggers",),
                "set_countdown": ("conditions", "subRegions", "cooldownTextDisabled"),
                "set_red_countdown": ("conditions", "subRegions", "cooldownTextDisabled"),
                "track_spell": ("triggers", "load", "id")
                if not full_switch(original, operation)
                else tuple(str(k) for k in (set(original) | set(updated)) - set(KEPT_ON_SWITCH)),
                "track_cooldown": tuple(
                    str(k) for k in (set(original) | set(updated)) - set(KEPT_ON_SWITCH)
                ),
                "set_cooldown_show": ("triggers",),
                "set_texts": ("subRegions",),
            }[operation.op]
        )
    if not equal(
        {key: value for key, value in original.items() if key not in allowed},
        {key: value for key, value in updated.items() if key not in allowed},
    ):
        raise AuraError("Unexpected change outside the approved settings.")
    if recipe_of(original) == "cooldown" or recipe_of(updated) == "cooldown":
        return  # Cooldown icons keep only the background element; check_icon verified it.
    if any(isinstance(op, TrackSpell) and full_switch(original, op) for op in operations):
        return  # A new draft switched to the spell layout; check_icon verified the result.
    previous = as_table(original["subRegions"])
    current = as_table(updated["subRegions"])
    editable_timer = (
        _timer_index(previous)
        if any(isinstance(op, Countdown | WarningColor) for op in operations)
        else None
    )
    toggled = {
        index
        for op in operations
        if isinstance(op, Texts)
        for kind, show in (("name", op.name), ("label", op.label))
        if show is not None
        for index in text_indices(previous, kind)  # type: ignore[arg-type]
    }
    for key, value in previous.items():
        if key == editable_timer:
            continue
        old = dict(as_table(value))
        new = dict(as_table(current[key]))
        if key in toggled:
            old.pop("text_visible", None)
            new.pop("text_visible", None)
        if not equal(old, new):
            raise AuraError("An existing icon element changed unexpectedly.")


def apply_icon(doc: Document, operations: tuple[Operation, ...]) -> Document:
    if any(op.target not in ("root", "node_1") for op in operations):
        raise AuraError("This icon has no other displays to edit.")
    icon = validate_icon(doc)
    updated = edit_icon(icon, operations)
    if equal(updated, icon):
        return doc
    result = inspect(encode({**doc.original, "d": updated}))
    validate_icon(result)
    check_icon_edit(icon, as_table(result.original["d"]), operations)
    return result
