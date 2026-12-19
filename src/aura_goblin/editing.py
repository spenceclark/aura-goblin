"""Typed, copy-on-write edits for the first two standalone Modern icon recipes."""

from collections.abc import Mapping
from dataclasses import dataclass
from functools import cache
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .candidate import moonfire, rejuvenation
from .codec import encode
from .compatibility import PACK
from .document import Document, inspect
from .paladin import countdown_text, judgement_icon, seal_icon
from .serialization import AuraError, MutableTable, Table, Value, equal


class _Strict(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class _Operation(_Strict):
    target: Literal["root"] = "root"


class Resize(_Operation):
    op: Literal["resize"]
    width: int = Field(gt=0, le=1024)
    height: int = Field(gt=0, le=1024)


class Offset(_Operation):
    op: Literal["set_screen_offset"]
    x: int
    y: int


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


class WarningColor(_Operation):
    op: Literal["set_red_countdown"]
    below_seconds: int = Field(ge=0, le=3600)


type Operation = Annotated[
    Resize | Offset | Glow | Visibility | Caster | Countdown | WarningColor,
    Field(discriminator="op"),
]


class Proposal(_Strict):
    base_revision: int = Field(ge=0)
    operations: tuple[Operation, ...] = Field(min_length=1, max_length=7)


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
    "load": {k: {"multi": {}} for k in ("talent", "spec", "size")},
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
def _templates() -> tuple[Table, ...]:
    return tuple(
        as_table(inspect(make()).original["d"])
        for make in (rejuvenation, seal_icon, moonfire, judgement_icon)
    )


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
    icon = as_table(doc.original["d"])
    regions = as_table(icon.get("subRegions"))
    conditions = as_table(icon.get("conditions"))
    if len(regions) > 5 or len(conditions) > 3:
        raise AuraError("Additional elements or conditions require review.")
    index = _glow_index(regions)
    timer = _timer_index(regions)
    effects(icon)
    never_load(icon)
    trigger = trigger_of(icon)
    for field in ("width", "height", "xOffset", "yOffset"):
        number = icon.get(field)
        if isinstance(number, bool) or not isinstance(number, int | float):
            raise AuraError("Invalid icon dimensions or position.")
        if field in ("width", "height") and number <= 0:
            raise AuraError("Icon dimensions must be positive.")
    for template in _templates():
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
        expected["subRegions"] = dict(enumerate(parts, 1))
        if _matches(icon, expected, "icon"):
            return icon
    raise AuraError(
        "Only known Rejuvenation, Seal, Moonfire and Judgement icons are editable. Custom or unknown settings require review."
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
    if before.displays != after.displays:
        raise AuraError("Cannot compare different icons.")
    changes: list[str] = []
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
    ):
        if left != right:
            if label == "Red countdown":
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


def _apply(doc: Document, operations: tuple[Operation, ...]) -> Document:
    icon = dict(validate_icon(doc))
    if len({op.op for op in operations}) != len(operations):
        raise AuraError("Specify each edit only once per turn.")
    regions = dict(as_table(icon["subRegions"]))
    late, red = effects(icon)
    trigger = dict(trigger_of(icon))
    timer_op = next((op for op in operations if isinstance(op, Countdown)), None)
    for op in operations:
        if isinstance(op, Resize):
            icon["width"], icon["height"] = op.width, op.height
        elif isinstance(op, Offset):
            icon["xOffset"], icon["yOffset"] = op.x, op.y
        elif isinstance(op, Visibility):
            trigger["secretShowOn"] = SHOW[op.mode]
        elif isinstance(op, Caster):
            if trigger["unit"] != "target":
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
    if equal(icon, doc.original["d"]):
        return doc
    result = inspect(encode({**doc.original, "d": icon}))
    validate_icon(result)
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
            }[operation.op]
        )
    original = as_table(doc.original["d"])
    updated = as_table(result.original["d"])
    if not equal(
        {key: value for key, value in original.items() if key not in allowed},
        {key: value for key, value in updated.items() if key not in allowed},
    ):
        raise AuraError("Unexpected change outside the approved settings.")
    previous = as_table(original["subRegions"])
    current = as_table(updated["subRegions"])
    editable_timer = (
        _timer_index(previous)
        if any(isinstance(op, Countdown | WarningColor) for op in operations)
        else None
    )
    if any(
        key != editable_timer and not equal(value, current[key]) for key, value in previous.items()
    ):
        raise AuraError("An existing icon element changed unexpectedly.")
    return result


@dataclass(frozen=True)
class History:
    """Immutable single-session history. Revision numbers never rewind on undo."""

    documents: tuple[Document, ...]
    cursor: int = 0
    revision: int = 0

    @classmethod
    def start(cls, paste: str) -> History:
        doc = inspect(paste)
        validate_icon(doc)
        return cls((doc,))

    @property
    def current(self) -> Document:
        return self.documents[self.cursor]

    def _check(self, base_revision: int) -> None:
        if base_revision != self.revision:
            raise AuraError("Stale revision. Reload the current icon.")

    def apply(self, proposal: Proposal) -> History:
        self._check(proposal.base_revision)
        updated = _apply(self.current, proposal.operations)
        if updated is self.current:
            return self
        return History(
            (*self.documents[: self.cursor + 1], updated), self.cursor + 1, self.revision + 1
        )

    def navigate(self, direction: Literal["undo", "redo"], base_revision: int) -> History:
        self._check(base_revision)
        if direction not in ("undo", "redo"):
            raise AuraError("Choose undo or redo.")
        cursor = self.cursor + (-1 if direction == "undo" else 1)
        if not 0 <= cursor < len(self.documents):
            raise AuraError("No revision in that direction.")
        return History(self.documents, cursor, self.revision + 1)
