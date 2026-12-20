"""Typed, copy-on-write edits for recognised ForeverAuras displays."""

from collections.abc import Mapping
from functools import cache
from types import MappingProxyType
from typing import Annotated, Literal, Self, cast

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer, model_validator

from . import aura_filters, catalogue, cooldowns, duration, gamedata, text_style
from . import regions as presentation
from .candidate import expiry_icon
from .codec import encode
from .compatibility import PACK, Recipe
from .custom_code import findings
from .document import Document, inspect
from .layouts import countdown_text
from .paladin import judgement_icon
from .provenance import require_editable_format
from .recipes import RECIPES
from .serialization import AuraError, MutableTable, Table, Value, equal
from .spells import AURA_RECIPES, CLASSES, aura_label, check_ids, checked_aura_type
from .spells import resolve as resolve_spell
from .validation import AuraType, DesignError, DisplayName, NodeId, SpellKey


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


class Countdown(_Operation, text_style.TextStyle):
    op: Literal["set_countdown"]


class CountText(_Operation, text_style.TextStyle):
    op: Literal["set_count_text"]


class Texts(_Operation):
    """Show or hide an icon's spell name text and its other labels, such as "YOU"."""

    op: Literal["set_texts"]
    name: bool | None = None
    label: bool | None = None


class WarningColor(_Operation):
    op: Literal["set_red_countdown"]
    below_seconds: int = Field(ge=0, le=3600)


class Rename(_Operation):
    op: Literal["rename"]
    display_name: DisplayName


class TrackSpell(_Operation):
    """Start an aura using spell matching or total duration. New drafts only."""

    op: Literal["track_spell"]
    display_name: DisplayName | None = None
    player_named: bool = False
    aura_type: AuraType | None = None
    spell: SpellKey | None = None
    match_by_duration: duration.TotalDuration | None = None
    effect: str | None = Field(default=None, min_length=1, max_length=80)
    unit: Literal["player", "target"]
    caster: Literal["mine", "any"]
    display: presentation.Display | None = None

    @model_validator(mode="after")
    def _match(self) -> Self:
        if (self.spell is None) == (self.match_by_duration is None):
            raise ValueError("Choose a spell or a duration filter.")
        if self.match_by_duration and (self.effect or not self.aura_type):
            raise ValueError(
                "Duration matching needs a buff or debuff filter without a named effect."
            )
        return self


class SetDuration(_Operation):
    op: Literal["set_duration"]
    match_by_duration: duration.TotalDuration


class SetAuraFilters(_Operation):
    op: Literal["set_aura_filters"]
    aura_filters: aura_filters.AuraFilters | Literal["clear"]


class _Tracking(_Operation):
    display_name: DisplayName | None = None
    player_named: bool = False
    # Preserve the original saved spell key and distinguish items even if IDs coincide.
    spell: SpellKey | None = None
    source: cooldowns.ItemSource | None = None
    activation: cooldowns.Activation | None = None
    inventory_count: cooldowns.ItemId | None = None
    display: presentation.Display | None = None

    @model_validator(mode="after")
    def _one_source(self) -> Self:
        if isinstance(self, AddAura) and self.match_by_duration:
            if (
                self.kind != "aura"
                or self.spell
                or self.source
                or self.effect
                or not self.aura_type
            ):
                raise ValueError("Choose total duration alone for a buff or debuff.")
            return self
        if (self.spell is None) == (self.source is None):
            raise ValueError("Choose exactly one spell, item or equipment slot.")
        if self.display and self.inventory_count:
            raise ValueError("Inventory count overlays require icons.")
        return self


class TrackCooldown(_Tracking):
    """Turn a new draft into a cooldown display."""

    op: Literal["track_cooldown"]
    show: cooldowns.Show


class CooldownShow(_Operation):
    """When a cooldown icon shows: while on cooldown, when ready or always."""

    op: Literal["set_cooldown_show"]
    show: cooldowns.Show


class SetItemSource(_Operation):
    """Retarget one existing item or equipment timer without replacing the display."""

    op: Literal["set_item_source"]
    source: cooldowns.ItemSource
    display_name: DisplayName | None = None


class SetActivation(_Operation):
    """Replace all extra cooldown requirements or explicitly clear them with null."""

    op: Literal["set_activation"]
    activation: cooldowns.Activation | None


class SetInventoryCount(_Operation):
    """Show the count for an exact item or explicitly remove the count with null."""

    op: Literal["set_inventory_count"]
    inventory_count: cooldowns.ItemId | None


class SetDisplay(_Operation):
    """Patch appearance on a supported bar or text region."""

    op: Literal["set_display"]
    display: presentation.Display


# Pending choices are hashed for deduplication and must not change after review.
def _freeze[T](values: Mapping[str, T]) -> Mapping[str, T]:
    return MappingProxyType(dict(values))


type _Changes[T] = Annotated[
    Mapping[str, T], Field(min_length=1), AfterValidator(_freeze), PlainSerializer(dict)
]


class SetProperties(_Operation):
    """Set catalogue-approved native properties together on one icon."""

    op: Literal["set_properties"]
    properties: _Changes[bool | float]

    def __hash__(self) -> int:
        return hash((self.op, self.target, frozenset(self.properties.items())))


class SetLoad(_Operation):
    """Apply partial player-state restrictions without changing class or Never load."""

    op: Literal["set_load"]
    load: _Changes[bool | Literal["clear"]]

    def __hash__(self) -> int:
        return hash((self.op, self.target, frozenset(self.load.items())))


MemberEdit = Annotated[
    Resize
    | Glow
    | Countdown
    | CountText
    | Visibility
    | WarningColor
    | SetProperties
    | SetLoad
    | SetAuraFilters,
    Field(discriminator="op"),
]


class AddAura(_Tracking):
    """Build one new aura or cooldown display inside the group."""

    op: Literal["add_aura"]
    group_name: DisplayName | None = None
    aura_type: AuraType | None = None
    match_by_duration: duration.TotalDuration | None = None
    kind: Literal["aura", "cooldown"] = "aura"
    effect: str | None = Field(default=None, min_length=1, max_length=80)
    unit: Literal["player", "target"] = "player"
    caster: Literal["mine", "any"] = "any"
    show: cooldowns.Show = "always"
    settings: tuple[MemberEdit, ...] = Field(default=(), max_length=8)

    @model_validator(mode="after")
    def _item_cooldown(self) -> Self:
        if self.aura_type and self.kind != "aura":
            raise ValueError("Only auras have a buff or debuff filter.")
        if self.effect is not None and self.kind != "aura":
            raise ValueError("A named effect requires an aura.")
        if (self.source or self.activation or self.inventory_count) and self.kind != "cooldown":
            raise ValueError(
                "Items, equipment slots, counts and activation filters require a cooldown icon."
            )
        return self


class Arrange(_Operation):
    """Line up direct group members in order, keeping the first one in place."""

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
    | CountText
    | WarningColor
    | Texts
    | TrackSpell
    | SetDuration
    | SetAuraFilters
    | TrackCooldown
    | CooldownShow
    | SetItemSource
    | SetActivation
    | SetInventoryCount
    | SetDisplay
    | SetProperties
    | SetLoad
    | AddAura
    | Arrange
    | Reorder
    | Rename
    | MakeCopy,
    Field(discriminator="op"),
]


MAX_MEMBERS = 24  # One group root and up to 23 icons.


class Proposal(_Strict):
    base_revision: int = Field(ge=0)
    # Only an explicit multi-member design can edit several existing targets.
    member_targets: tuple[NodeId, ...] = Field(default=(), max_length=MAX_MEMBERS)
    # Each existing member can own distinct timer and quantity styles in a revision.
    operations: tuple[Operation, ...] = Field(min_length=1, max_length=2 * MAX_MEMBERS + 9)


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
        **catalogue.defaults(),
        "cooldownTextDisabled": PACK.icon_defaults["cooldownTextDisabled"],
        "useCooldownModRate": PACK.icon_defaults["useCooldownModRate"],
        "frameStrata": 1,
        "desaturate": PACK.icon_defaults["desaturate"],
        "inverse": PACK.icon_defaults["inverse"],
        "keepAspectRatio": PACK.icon_defaults["keepAspectRatio"],
        "progressSource": {1: -1, 2: ""},
    },
    # Optional fields populated when the native region loads (AuraBar.lua,
    # RegionPrototype.lua and Text.lua). Match only exact defaults.
    "aurabar": {
        "alpha": 1,
        "frameStrata": 1,
        "authorOptions": {},
        "config": {},
        "iconSource": -1,
        "icon_side": "RIGHT",
        "icon_color": {1: 1, 2: 1, 3: 1, 4: 1},
        "zoom": 0,
        "desaturate": False,
        "adjustedMax": "",
        "adjustedMin": "",
        "useAdjustededMax": False,
        "useAdjustededMin": False,
        "barColor2": {1: 1, 2: 1, 3: 0, 4: 1},
        "enableGradient": False,
        "gradientOrientation": "HORIZONTAL",
        "spark": False,
        "sparkWidth": 10,
        "sparkHeight": 30,
        "sparkColor": {1: 1, 2: 1, 3: 1, 4: 1},
        "sparkTexture": r"Interface\CastingBar\UI-CastingBar-Spark",
        "sparkBlendMode": "ADD",
        "sparkOffsetX": 0,
        "sparkOffsetY": 0,
        "sparkRotationMode": "AUTO",
        "sparkRotation": 0,
        "sparkHidden": "NEVER",
    },
    "text": {
        "alpha": 1,
        "frameStrata": 1,
        "authorOptions": {},
        "config": {},
        "customTextUpdate": "event",
        "shadowColor": {1: 0, 2: 0, 3: 0, 4: 1},
        "shadowXOffset": 1,
        "shadowYOffset": -1,
        # Text.lua persists formatter defaults from ForeverAuras.lua and Types.lua.
        "displayText_format_n_format": "none",
        "displayText_format_p_format": "timed",
        "displayText_format_p_time_format": 0,
        "displayText_format_p_time_dynamic_threshold": 60,
        "displayText_format_p_time_precision": 1,
        "displayText_format_p_time_mod_rate": True,
        "displayText_format_p_time_legacy_floor": False,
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
        # SubText's formatter getter persists these defaults when an indexed
        # count is first drawn (ForeverAuras.lua, Private.CreateFormatters).
        **{f"text_text_format_{index}.stacks_format": "none" for index in (2, 3, 4)},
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


def _matches_display(icon: Table, expected: Table) -> bool:
    """Compare known fields without rewriting the imported schema or extension data."""
    region = str(icon["regionType"])
    schema = icon.get("internalVersion")
    if type(schema) is int and schema > PACK.schema_version:
        # Only the display root is extensible. Trigger/condition/subregion layouts
        # must still match exactly before a recipe can modify those structures.
        known = expected.keys() | _DEFAULTS.get(region, {}).keys()
        icon = {key: value for key, value in icon.items() if key in known}
        expected = {**expected, "internalVersion": schema}
    return _matches(icon, expected, region)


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


def judgement_effect(icon: Table) -> str | None:
    """Only a single reviewed Name(s) filter can narrow the Judgement template."""
    names = trigger_of(icon).get("auraRankSpellIDs")
    if isinstance(names, Mapping) and len(names) == 1:
        name = as_table(names).get(1)
        if isinstance(name, str) and name in PACK.judgements:
            return name
    return None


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
    return tuple(
        (recipe, as_table(inspect(make()).original["d"])) for recipe, make in RECIPES.items()
    )


def _spell_template(icon: Table) -> Table | None:
    """Rebuild the supported Modern trigger independently of its presentation."""
    trigger = trigger_of(icon)
    total = duration.read(trigger)
    stored = trigger.get("auraspellids", {})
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
        if total:
            if ids or trigger.get("secretUseSpellIDs", False) is not False:
                return None
        else:
            check_ids(ids)
        made = expiry_icon(
            "spell",
            player_class,
            ids,
            own_only=aura_filters.native(trigger).get("PLAYER") is True,
            target=trigger.get("unit") == "target",
            aura_type=aura_type_of(trigger),
            match_by_duration=total,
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


def load_filters(icon: Table) -> dict[str, bool]:
    """Explicit native tristates. An omitted key means unrestricted."""
    load = as_table(icon.get("load"))
    result: dict[str, bool] = {}
    for key in catalogue.LOAD_IDS:
        field = catalogue.load_field(key)
        if field in load:
            value = load[field]
            if type(value) is not bool:
                raise AuraError("Unsupported player-state load filter.")
            result[key] = value
    return result


def _load_state(value: bool | None) -> str:
    if value is None:
        return "unrestricted"
    return "required" if value else "excluded"


def describe_load(values: Mapping[str, bool]) -> str:
    if not values:
        return ""
    filters = [f"{catalogue.load_label(k)} {_load_state(v)}" for k, v in values.items()]
    return " Load only when all filters match (" + ", ".join(filters) + ")."


def _player_flags(original: Table) -> MutableTable:
    """Only the player-state filters and Never load survive a recipe switch."""
    result: MutableTable = {}
    if "use_never" in as_table(original["load"]):
        result["use_never"] = never_load(original)
    for key, value in load_filters(original).items():
        result[catalogue.load_field(key)] = value
    return result


def _with_load(template: Table, original: Table) -> MutableTable:
    return {**as_table(template["load"]), **_player_flags(original)}


def _edited_load(icon: Table, op: SetLoad) -> MutableTable:
    catalogue.validate_load(op.load)
    result = dict(as_table(icon["load"]))
    for key, value in op.load.items():
        field = catalogue.load_field(key)
        if value == "clear":
            result.pop(field, None)
        else:
            result[field] = value
    return result


def _load_changes(old: Table, new: Table) -> list[str]:
    left, right = load_filters(old), load_filters(new)
    return [
        f"{catalogue.load_label(key)} changed from {_load_state(left.get(key))} "
        f"to {_load_state(right.get(key))}."
        for key in catalogue.LOAD_IDS
        if left.get(key) != right.get(key)
    ]


def validate_icon(doc: Document) -> Table:
    if (
        len(doc.displays) != 1
        or doc.displays[0].region not in presentation.REGIONS
        or not doc.displays[0].uid
    ):
        raise AuraError("Select a supported standalone display with a UID.")
    require_editable_format(doc)
    if doc.newer_schema and next(findings(doc), None):
        raise AuraError("Custom code needs review. This display is inspection-only.")
    return check_icon(as_table(doc.original["d"]))


def check_icon(icon: Table) -> Table:
    """Match a recipe template. A group member may also carry its parent link."""
    recipe_of(icon)
    return icon


def _stored_properties(icon: Table) -> dict[str, bool | float]:
    values = {key: icon[key] for key in catalogue.PROPERTY_IDS if key in icon}
    if values:
        catalogue.validate_properties(values)
    return cast(dict[str, bool | float], values)


def icon_properties(icon: Table) -> dict[str, bool | float]:
    """Read effective values without adding omitted defaults to imported data."""
    if icon.get("regionType") != "icon":
        return {}
    return {**catalogue.defaults(), **_stored_properties(icon)}


def aura_type_of(trigger: Table) -> AuraType:
    return "debuff" if trigger.get("debuffType") == "HARMFUL" else "buff"


PLAYER_DEBUFF_WARNING = (
    "The client can reject spell ID filters for debuffs on you even outside combat. "
    "Only spells marked NeverSecret bypass this restriction."
)


def player_debuff_notice(ids: tuple[int, ...]) -> str:
    spells = gamedata.current().spells
    if spells.aura_flag(ids) == "NeverSecret":
        return "Game data marks this aura NeverSecret. Verify the match in game."
    seconds = spells.fixed_seconds(ids)
    if seconds is None:
        return PLAYER_DEBUFF_WARNING
    return (
        f"{PLAYER_DEBUFF_WARNING} You can try Total Duration = {seconds:g}s instead. "
        "Other debuffs with that duration can also appear."
    )


def recipe_of(icon: Table) -> Recipe:
    """The tested recipe this icon matches, or an error."""
    if "parent" in icon:
        if not isinstance(icon["parent"], str):
            raise AuraError("Invalid parent link.")
        return recipe_of({key: value for key, value in icon.items() if key != "parent"})
    _check_place(icon)
    appearance = presentation.display_of(icon)
    properties = _stored_properties(icon) if appearance is None else {}
    if cooldowns.is_cooldown(icon):
        return _cooldown_recipe(icon, properties, appearance)
    trigger = trigger_of(icon)
    total = duration.read(trigger)
    filters = aura_filters.read(trigger)
    if total:
        if visibility(icon) != "active":
            raise DesignError("Total duration matching requires active visibility.")
    elif trigger.get("unit") == "player" and aura_type_of(trigger) == "debuff":
        # SecretAuraSingle.lua rejects NeedsMissing. Active matches still depend on
        # Blizzard_AuraContainerUtil.CanApplyIdentityCandidateFilters, even out of combat.
        if visibility(icon) != "active":
            raise DesignError("Player debuffs tracked by spell ID support only active visibility.")
        if as_table(icon.get("load")).get(catalogue.load_field("combat")) is True:
            raise DesignError(
                "This editor blocks combat-only loading for player debuffs by spell ID. "
                + PLAYER_DEBUFF_WARNING
            )
    if appearance and visibility(icon) != "active":
        raise AuraError("Aura bars and text require an active aura.")
    regions = as_table(icon.get("subRegions"))
    conditions = as_table(icon.get("conditions"))
    if len(regions) > 5 or len(conditions) > 3:
        raise AuraError("Additional elements or conditions require review.")
    index = _glow_index(regions)
    timer = _timer_index(regions)
    effects(icon)
    never_load(icon)
    candidates = list(_templates())
    derived = _spell_template(icon)
    if derived is not None:
        candidates.append(("spell", derived))
    for recipe, template in candidates:
        if aura_type_of(trigger_of(template)) != aura_type_of(trigger):
            continue
        base = as_table(template["subRegions"])
        parts = [item for item in base.values() if as_table(item)["type"] != "subglow"]
        if timer is not None:
            timer_size(icon)
            actual = as_table(regions[timer])
            custom: Table = text_style.template(countdown_text(), actual)
            if len(parts) == 1:
                parts.append(custom)
            else:
                parts[1] = custom
        if index is not None:
            parts.insert(index - 1, {"type": "subglow", "glow": False, "glowType": "buttonOverlay"})
        expected: MutableTable = {**template, **properties}
        if timer:
            expected["cooldownTextDisabled"] = True
        tr: MutableTable = dict(trigger_of(template))
        if total:
            if recipe != "spell":
                continue
            # Keep the validated numeric/text representation and omitted defaults on import.
            tr["secretTotal"] = trigger["secretTotal"]
            if trigger.get("useExactSpellId") is False:
                tr["useExactSpellId"] = False  # Older duration-only exports.
            for key in (
                "secretTotalOperator",
                "secretUseSpellIDs",
                "useExactSpellId",
                "auraspellids",
            ):
                if key not in trigger:
                    tr.pop(key, None)
        if recipe == "judgement" and (effect := judgement_effect(icon)):
            tr["auraRankSpellIDs"] = {1: effect}
        tr["secretShowOn"] = SHOW[visibility(icon)]
        if tr["unit"] == "target" and not aura_filters.native(trigger).get("PLAYER"):
            tr.pop("nativeFilters", None)
        if filters:
            aura_filters.write(tr, filters)
        for field in ("includeDispelTypes", "excludeDispelTypes", "nativeFilters"):
            if field in trigger and trigger[field] == {} and field not in tr:
                tr[field] = {}
        expected["triggers"] = {1: {"trigger": tr, "untrigger": {}}, "activeTriggerMode": 1}
        for key in ("uid", "id", "width", "height", "xOffset", "yOffset"):
            expected[key] = icon[key]
        expected["conditions"] = conditions
        expected["load"] = _with_load(template, icon)
        if appearance:
            converted = presentation.build(expected, appearance, keep_size=True)
            if _matches_display(icon, converted):
                return recipe
            continue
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
        if _matches_display(icon, expected):
            return recipe
    raise AuraError(
        "Only tested buff and debuff layouts are editable. Custom or unknown settings require review."
    )


def _check_place(icon: Table) -> None:
    for field in ("width", "height", "xOffset", "yOffset"):
        number = icon.get(field)
        if isinstance(number, bool) or not isinstance(number, int | float):
            raise AuraError("Invalid display dimensions or position.")
        if field in ("width", "height") and number <= 0:
            raise AuraError("Display dimensions must be positive.")


def _cooldown_recipe(
    icon: Table, properties: dict[str, bool | float], appearance: presentation.Display | None
) -> Recipe:
    never_load(icon)
    template = cooldowns.template(icon)
    if template is not None:
        expected: MutableTable = {**template, **properties}
        for key in ("uid", "id", "width", "height", "xOffset", "yOffset"):
            expected[key] = icon[key]
        expected["load"] = _with_load(template, icon)
        if appearance:
            if cooldowns.show(icon) == "ready" and not (
                isinstance(appearance, presentation.Text) and appearance.format == "name"
            ):
                raise DesignError(
                    "A ready spell has no remaining timer. Choose name text or track the cooldown."
                )
            expected = presentation.build(expected, appearance, keep_size=True)
        else:
            actual = as_table(icon.get("subRegions"))
            parts = dict(as_table(expected["subRegions"]))
            if 2 in parts:
                parts[2] = text_style.template(as_table(parts[2]), as_table(actual.get(2)))
            if (timer := _timer_index(actual)) is not None:
                parts[len(parts) + 1] = text_style.template(
                    countdown_text(), as_table(actual[timer])
                )
                expected["cooldownTextDisabled"] = True
            expected["subRegions"] = parts
        if _matches_display(icon, expected):
            return "cooldown"
    raise AuraError(
        "Only tested cooldown layouts are editable. Custom or unknown settings require review."
    )


def glow_threshold(icon: Table) -> int | float | None:
    return effects(icon)[0]


def caster_label(icon: Table) -> str:
    return "Mine only" if aura_filters.native(trigger_of(icon)).get("PLAYER") else "Any caster"


TEXT_DEFAULTS = {
    "countdown": text_style.read(countdown_text()),
    "count_text": text_style.read(cooldowns.count_text(2)),
}


def text_layers(icon: Table) -> dict[str, text_style.TextStyle]:
    layers: dict[str, text_style.TextStyle] = {}
    if icon.get("regionType") != "icon":
        return layers
    regions = as_table(icon["subRegions"])
    if index := _timer_index(regions):
        layers["countdown"] = text_style.read(as_table(regions[index]))
    if cooldowns.is_cooldown(icon) and cooldowns.inventory_count(icon):
        layers["count_text"] = text_style.read(as_table(regions[2]))
    return layers


def describe_layers(icon: Table, before: Table | None = None) -> list[str]:
    previous = text_layers(before) if before else {}
    changes: list[str] = []
    for name, style in text_layers(icon).items():
        delta = text_style.differences(style, previous.get(name, TEXT_DEFAULTS[name]))
        if name == "countdown":
            if not cooldowns.is_cooldown(icon):
                # Aura reviews already show timer_label, except for size while hidden.
                delta.pop("visible", None)
                if style.visible:
                    delta.pop("size", None)
            elif name not in previous:
                delta["size"] = style.size
        label = "Countdown" if name == "countdown" else "Inventory count"
        if description := text_style.describe(label, delta):
            changes.append(description)
    return changes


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
    if not _matches(
        as_table(after.original["d"]), as_table(before.original["d"]), before.displays[0].region
    ):
        raise AuraError("Icon fields differ beyond recognized addon defaults.")


def review(before: Document, after: Document) -> tuple[str, ...]:
    """Report only verified settings, without interpolating imported strings."""
    old, new = validate_icon(before), validate_icon(after)
    if not same_displays(before, after):
        raise AuraError("Cannot compare different icons.")
    return compare_icons(old, new)


def same_displays(before: Document, after: Document) -> bool:
    """Presentation switches can change the region while keeping the display identity."""
    if len(before.displays) == len(after.displays) == 1:
        old, new = before.displays[0], after.displays[0]
        if old.region in presentation.REGIONS and new.region in presentation.REGIONS:
            return old.model_copy(update={"region": new.region}) == new
    return before.displays == after.displays


def aura_ids(icon: Table) -> tuple[int, ...]:
    stored = as_table(trigger_of(icon)["auraspellids"])
    return tuple(int(str(stored[i])) for i in range(1, len(stored) + 1))


def _tracked(icon: Table) -> str:
    trigger = trigger_of(icon)
    if total := duration.read(trigger):
        unit = "your target" if trigger["unit"] == "target" else "yourself"
        return (
            f"a {aura_type_of(trigger)} on {unit} with {total.label()}. "
            + duration.WARNING.rstrip(".")
        )
    if trigger.get("secretUseRankSpellIDs"):
        if trigger.get("unit") == "target":
            return (judgement_effect(icon) or "any listed Judgement") + " on your target"
        return "your active Paladin seal"
    label = aura_label(aura_ids(icon))
    target = trigger.get("unit") == "target"
    if not target and aura_type_of(trigger) == "debuff":
        return (
            label + " as a debuff on yourself. " + player_debuff_notice(aura_ids(icon)).rstrip(".")
        )
    if target and aura_type_of(trigger) == "buff":
        return label + " as a buff on a friendly target"
    return label + (" on your target" if target else " on yourself")


def _display_value(key: str, value: bool | float) -> str:
    if isinstance(value, bool):
        return "on" if value else "off"
    return f"{value * 100:g}%" if catalogue.is_fraction(key) else f"{value:g}"


def describe_properties(properties: Mapping[str, bool | float]) -> str:
    """Show overrides to the player, including on the first creation review."""
    defaults = catalogue.defaults()
    return "".join(
        f" {catalogue.label(key)} is {_display_value(key, value)}."
        for key, value in properties.items()
        if value != defaults[key]
    )


def _property_changes(old: Table, new: Table) -> list[str]:
    prior, appearance = presentation.display_of(old), presentation.display_of(new)
    if prior or appearance:
        if prior == appearance:
            return []
        return [
            presentation.describe_display(appearance).strip()
            if appearance
            else "Changed to an icon."
        ]
    previous = icon_properties(old)
    return [
        f"{catalogue.label(key)} changed from {_display_value(key, previous[key])} "
        f"to {_display_value(key, value)}."
        for key, value in icon_properties(new).items()
        if previous[key] != value
    ]


def _place_changes(old: Table, new: Table) -> list[str]:
    changes: list[str] = []
    for label, a, b in (("Size", "width", "height"), ("Screen offset", "xOffset", "yOffset")):
        if (old[a], old[b]) != (new[a], new[b]):
            changes.append(f"{label} changed from ({old[a]}, {old[b]}) to ({new[a]}, {new[b]}).")
    if never_load(old) != never_load(new):
        changes.append("Never load switched " + ("on." if never_load(new) else "off."))
    return changes + _property_changes(old, new) + _load_changes(old, new)


def _compare_cooldowns(old: Table, new: Table) -> tuple[str, ...]:
    changes: list[str] = []
    prior_source = cooldowns.item_source(old) if cooldowns.is_cooldown(old) else None
    source = cooldowns.item_source(new)
    retargeted = (
        prior_source is not None
        and source is not None
        and source != prior_source
        and old["id"] == new["id"]
    )
    if retargeted:
        changes.append(
            f"Cooldown changed from {cooldowns.label(old)} to {cooldowns.label(new)}. "
            "The existing display name stays unchanged."
        )
        changes.append(cooldowns.ITEM_LIMITS)
    elif not cooldowns.is_cooldown(old) or cooldowns.identity(old) != cooldowns.identity(new):
        changes.append(f"Now shows the cooldown of {cooldowns.label(new)}.")
        if source:
            changes.append(cooldowns.ITEM_LIMITS)
    activation = cooldowns.activation_of(new)
    if not cooldowns.is_cooldown(old) or cooldowns.show(old) != cooldowns.show(new):
        changes.append(f"Shows: {cooldowns.visibility_label(new)}.")
    previous = cooldowns.activation_of(old) if cooldowns.is_cooldown(old) else None
    if previous != activation:
        if previous:
            changes.append(
                f"Removed the requirement that {cooldowns.describe_activation(previous)}."
            )
        if activation:
            changes.append(f"Show only if {cooldowns.describe_activation(activation)}.")
    elif retargeted and activation:
        changes.append(f"Still requires that {cooldowns.describe_activation(activation)}.")
    old_count = cooldowns.inventory_count(old) if cooldowns.is_cooldown(old) else None
    count = cooldowns.inventory_count(new)
    if count != old_count:
        if old_count:
            changes.append(f"Removed the inventory count for item {old_count}.")
        if count:
            changes.append(cooldowns.describe_count(count))
    elif retargeted and count:
        name = cooldowns.item_label(cooldowns.Item(type="item", item_id=count))
        changes.append(f"The inventory count still tracks {name}.")
    changes.extend(describe_layers(new, old))
    return tuple(changes + _place_changes(old, new))


def compare_icons(old: Table, new: Table) -> tuple[str, ...]:
    if cooldowns.is_cooldown(new):
        return _compare_cooldowns(old, new)
    if cooldowns.is_cooldown(old):
        removed = ("Removed all item filters.",) if cooldowns.activation_of(old) else ()
        if cooldowns.inventory_count(old):
            removed += ("Removed the inventory count.",)
        if filters := aura_filters.read(trigger_of(new)):
            removed += (f"Aura filters now {filters.describe()}.",)
        return (f"Now tracks {_tracked(new)}.", *removed, *_place_changes(old, new))
    changes: list[str] = []
    current = aura_filters.read(trigger_of(new))
    if current != aura_filters.read(trigger_of(old)):
        changes.append(
            f"Aura filters now {current.describe()}."
            if current
            else "Cleared dispel and aura flag filters."
        )
    if any(
        not equal(trigger_of(old).get(key, {}), trigger_of(new).get(key, {}))
        for key in (
            "auraspellids",
            "auraRankSpellIDs",
            "unit",
            "debuffType",
            "secretUseTotal",
            "secretTotal",
            "secretTotalOperator",
        )
    ):
        if duration.read(trigger_of(new)) and not duration.read(trigger_of(old)):
            changes.append("Removed the spell ID filter.")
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
    changes.extend(describe_layers(new, old))
    changes.extend(_property_changes(old, new))
    changes.extend(_load_changes(old, new))
    if changes and visibility(new) == "missing":
        changes.append("Countdown and expiry glow are inactive in missing-only mode.")
    return tuple(changes)


def _set_properties(icon: MutableTable, operation: SetProperties) -> None:
    catalogue.validate_properties(operation.properties)
    current = icon_properties(icon)
    for key, value in operation.properties.items():
        if current[key] != value:
            # Lua serializes whole numbers as integers on re-export.
            icon[key] = int(value) if isinstance(value, float) and value.is_integer() else value


def edit_icon(source: Table, operations: tuple[Operation, ...]) -> MutableTable:
    """Apply recipe operations to a validated icon table. Targets are resolved by the caller."""
    icon = dict(source)
    if len({op.op for op in operations}) != len(operations):
        raise AuraError("Specify each edit only once per turn.")
    appearance = presentation.display_of(source)
    track = next((op for op in operations if isinstance(op, TrackSpell | TrackCooldown)), None)
    if any(isinstance(op, SetDuration) for op in operations) and (
        track or recipe_of(source) not in EXPIRY_LAYOUT
    ):
        raise DesignError(
            "Total duration matching needs an existing Modern aura with an exact ID or duration filter."
        )
    if any(isinstance(op, SetItemSource) for op in operations) and (
        track or not cooldowns.is_cooldown(source) or cooldowns.item_source(source) is None
    ):
        raise DesignError("Change the source only on an existing item or equipment slot cooldown.")
    if track and (appearance or track.display):
        if any(isinstance(op, TrackSpell | TrackCooldown) and op is not track for op in operations):
            raise AuraError("Choose one display source.")
        if isinstance(track, TrackCooldown):
            paste = cooldowns.from_source(
                track.spell, track.source, track.show, track.activation, track.inventory_count
            )
            fresh = dict(as_table(inspect(paste).original["d"]))
        else:
            fresh = dict(
                aura_layout(
                    track.spell,
                    track.unit,
                    track.caster,
                    track.effect,
                    track.aura_type,
                    track.match_by_duration,
                )
            )
        if track.display:
            fresh = presentation.build(fresh, track.display)
        for field in ("uid", "xOffset", "yOffset"):
            fresh[field] = source[field]
        fresh["load"] = _with_load(fresh, source)
        return edit_icon(fresh, tuple(op for op in operations if op is not track))
    if appearance:
        for operation in operations:
            if isinstance(operation, Visibility) and operation.mode == "active":
                continue
            if not isinstance(
                operation,
                Resize
                | Offset
                | SetLoad
                | SetDisplay
                | Caster
                | SetDuration
                | SetAuraFilters
                | SetActivation
                | CooldownShow
                | SetItemSource,
            ):
                raise DesignError("That setting is unsupported on bars and standalone text.")
    elif any(isinstance(op, SetDisplay) for op in operations):
        raise DesignError("Select a supported progress bar or text display.")
    switch = next((op for op in operations if isinstance(op, TrackCooldown)), None)
    if switch or (
        recipe_of(source) == "cooldown" and not any(isinstance(op, TrackSpell) for op in operations)
    ):
        return _edit_cooldown(source, operations, switch)
    if any(isinstance(op, CooldownShow) for op in operations):
        raise DesignError("Cooldown visibility requires a cooldown icon.")
    if any(isinstance(op, SetActivation) for op in operations):
        raise DesignError("Item filters require a cooldown icon.")
    if any(isinstance(op, SetInventoryCount | CountText) for op in operations):
        raise DesignError("Inventory counts require a cooldown icon.")
    regions = dict(as_table(icon["subRegions"]))
    late, red = effects(icon) if recipe_of(source) != "cooldown" else (None, None)
    trigger = dict(trigger_of(icon))
    timer_op = next((op for op in operations if isinstance(op, Countdown)), None)
    # Switching the tracked spell comes first, so the other settings apply to the new icon.
    for op in sorted(operations, key=lambda op: not isinstance(op, TrackSpell)):
        if isinstance(op, Resize):
            icon["width"], icon["height"] = op.width, op.height
            if icon["regionType"] == "text":
                icon["fixedWidth"] = op.width
        elif isinstance(op, SetDisplay):
            icon.update(presentation.patch(icon, op.display))
        elif isinstance(op, Offset):
            icon["xOffset"], icon["yOffset"] = op.x, op.y
        elif isinstance(op, SetProperties):
            _set_properties(icon, op)
        elif isinstance(op, SetLoad):
            icon["load"] = _edited_load(icon, op)
        elif isinstance(op, Visibility):
            trigger["secretShowOn"] = SHOW[op.mode]
        elif isinstance(op, SetDuration):
            trigger.update(op.match_by_duration.fields())
        elif isinstance(op, SetAuraFilters):
            aura_filters.write(trigger, None if op.aura_filters == "clear" else op.aura_filters)
        elif isinstance(op, TrackSpell):
            made = aura_layout(
                op.spell, op.unit, op.caster, op.effect, op.aura_type, op.match_by_duration
            )
            if full_switch(source, op):
                # Another template: start from the spell layout at the same size and place.
                icon = {**made, **{k: source[k] for k in KEPT_ON_SWITCH if k in source}}
                regions = dict(as_table(icon["subRegions"]))
                late, red = effects(icon)
            fresh = dict(trigger_of(made))
            if not full_switch(source, op):
                fresh["secretShowOn"] = trigger.get("secretShowOn", "showOnActive")
            trigger = fresh
            icon["load"] = _with_load(made, source)
        elif isinstance(op, Caster):
            if trigger["unit"] != "target" and recipe_of(source) not in ("druid", "spell"):
                raise AuraError("Caster selection is only available on target debuffs.")
            aura_filters.set_caster(trigger, op.caster == "mine")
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
        or (timer_op and timer_op.visible is not False)
    ):
        raise DesignError(
            "visibility=missing shows only absence. A missing buff has no remaining time. "
            "Both active (hide on expiry) and always (grey on expiry) support a countdown or glow."
        )
    timer = _timer_index(regions)
    if timer_op or red:
        if timer_op and timer_op.visible is False:
            if any(isinstance(op, WarningColor) and op.below_seconds for op in operations):
                raise DesignError("Show the countdown to use a red warning.")
            red = None
        if timer is None:
            timer = len(regions) + 1
            regions[timer] = countdown_text()
        text = dict(as_table(regions[timer]))
        if timer_op:
            text = text_style.patch(text, timer_op)
        if red:
            text["text_visible"] = True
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


def _set_cooldown_inputs(
    icon: MutableTable, activation: cooldowns.Activation | None, count: int | None
) -> None:
    """Resolve final trigger indices once, preserving unchanged imported elements."""
    previous = cooldowns.activation_of(icon)
    old_count = cooldowns.inventory_count(icon)
    if (activation, count) == (previous, old_count):
        return
    entries, regions = as_table(icon["triggers"]), as_table(icon["subRegions"])
    updated, parts = cooldowns.compose(as_table(entries[1]), activation, count)
    # FA can add default fields on export. Keep them on any filter or
    # display-only count that moves to a new index without changing meaning.
    for index in (2, 3, 4):
        if index not in updated:
            break
        for old_index in (2, 3, 4):
            if old_index in entries and _matches(
                as_table(entries[old_index]), as_table(updated[index]), "entry"
            ):
                updated[index] = entries[old_index]
                break
    if count and old_count:
        # A display-only count can be retargeted or move as filters change.
        # Never copy a minimum-stock requirement into a display-only trigger.
        old_index = 2 + (len(previous.filters) if previous else 0)
        new_index = 2 + (len(activation.filters) if activation else 0)
        if old_index in entries and new_index in updated:
            old_entry = as_table(entries[old_index])
            updated[new_index] = {
                **old_entry,
                "trigger": {**as_table(old_entry["trigger"]), "itemName": count},
            }
        old_text = dict(as_table(regions[2]))
        token = str(as_table(parts[2])["text_text"])
        formatter = f"text_text_format_{str(old_text['text_text'])[1:]}_format"
        if formatter in old_text:
            old_text[f"text_text_format_{token[1:]}_format"] = old_text.pop(formatter)
        parts[2] = {**old_text, "text_text": token}
    icon["triggers"] = updated
    if icon["regionType"] == "icon":
        if (timer := _timer_index(regions)) is not None:
            # The indexed quantity always comes before the optional primary timer.
            parts[len(parts) + 1] = regions[timer]
        icon["subRegions"] = parts


def _cooldown_text(icon: MutableTable, operations: tuple[Operation, ...]) -> None:
    """Style only the final resolved tokens, after activation and quantity rebinding."""
    for op in operations:
        if not isinstance(op, Countdown | CountText):
            continue
        parts = dict(as_table(icon["subRegions"]))
        if isinstance(op, Countdown):
            index = _timer_index(parts) or len(parts) + 1
            if index not in parts:
                parts[index] = countdown_text()
            icon["cooldownTextDisabled"] = True
        else:
            if cooldowns.inventory_count(icon) is None:
                raise DesignError("Count text requires an inventory count on this icon.")
            index = 2
        parts[index] = text_style.patch(as_table(parts[index]), op)
        icon["subRegions"] = parts


def _edit_cooldown(
    source: Table, operations: tuple[Operation, ...], switch: TrackCooldown | None
) -> MutableTable:
    icon = dict(source)
    show = switch.show if switch else cooldowns.show(source)
    if switch:
        made = as_table(
            inspect(
                cooldowns.from_source(
                    switch.spell, switch.source, show, switch.activation, switch.inventory_count
                )
            ).original["d"]
        )
        icon = {**made, **{k: source[k] for k in KEPT_ON_SWITCH if k in source}}
        icon["load"] = _with_load(made, source)
    activation = cooldowns.activation_of(icon)
    retarget = next((op for op in operations if isinstance(op, SetItemSource)), None)
    count = (
        cooldowns.retarget_count(icon, retarget.source)
        if retarget
        else cooldowns.inventory_count(icon)
    )
    for op in operations:
        if isinstance(op, Resize):
            icon["width"], icon["height"] = op.width, op.height
            if icon["regionType"] == "text":
                icon["fixedWidth"] = op.width
        elif isinstance(op, SetDisplay):
            icon.update(presentation.patch(icon, op.display))
        elif isinstance(op, Offset):
            icon["xOffset"], icon["yOffset"] = op.x, op.y
        elif isinstance(op, CooldownShow):
            show = op.show
        elif isinstance(op, SetActivation):
            if switch:
                raise AuraError("Specify activation once when choosing a cooldown.")
            activation = op.activation
        elif isinstance(op, SetInventoryCount):
            if switch:
                raise AuraError("Specify the inventory count once when choosing a cooldown.")
            count = op.inventory_count
        elif isinstance(op, SetProperties):
            _set_properties(icon, op)
        elif isinstance(op, SetLoad):
            icon["load"] = _edited_load(icon, op)
        elif not isinstance(op, TrackCooldown | SetItemSource | Countdown | CountText):
            raise DesignError(
                "Cooldown icons support countdown and inventory text styles. Aura expiry effects require a buff or debuff."
            )
    if show == "ready" and cooldowns.item_source(icon):
        raise AuraError(cooldowns.ITEM_LIMITS)
    _set_cooldown_inputs(icon, activation, count)
    _cooldown_text(icon, operations)
    trigger = (
        cooldowns.retarget_trigger(icon, retarget.source, show)
        if retarget
        else {**trigger_of(icon), "genericShowOn": cooldowns.SHOW[show]}
    )
    entries = as_table(icon["triggers"])
    icon["triggers"] = {**entries, 1: {**as_table(entries[1]), "trigger": trigger}}
    return icon


EXPIRY_LAYOUT: tuple[Recipe, ...] = ("druid", "moonfire", "spell")


def aura_layout(
    spell: str | None,
    unit: str,
    caster: str,
    effect: str | None = None,
    aura_type: AuraType | None = None,
    match_by_duration: duration.TotalDuration | None = None,
) -> Table:
    """Build a Modern aura with one matching strategy."""
    if match_by_duration:
        if spell or effect or not aura_type:
            raise DesignError("Choose either a spell or total duration for a buff or debuff.")
        paste = expiry_icon(
            f"{aura_type.title()} with {match_by_duration.label()}",
            None,
            (),
            own_only=caster == "mine",
            target=unit == "target",
            aura_type=aura_type,
            match_by_duration=match_by_duration,
        )
        return as_table(inspect(paste).original["d"])
    if spell is None:
        raise DesignError("Choose a spell or total duration.")
    if AURA_RECIPES.get(spell) == "judgement":
        if unit != "target" or aura_type == "buff":
            raise AuraError(
                "Judgement leaves debuffs on your target, not a buff on you. Track those"
                " debuffs on your target, or Judgement's cooldown."
            )
        return as_table(inspect(judgement_icon(effect, own=caster == "mine")).original["d"])
    if effect is not None:
        raise AuraError("This spell has no selectable aura effect.")
    label, player_class, ids = resolve_spell(spell)
    paste = expiry_icon(
        label,
        player_class,
        ids,
        own_only=caster == "mine",
        target=unit == "target",
        aura_type=checked_aura_type(ids, aura_type),
    )
    return as_table(inspect(paste).original["d"])


def full_switch(source: Table, op: Operation) -> bool:
    """Whether tracking this spell replaces the whole layout rather than the trigger."""
    return isinstance(op, TrackSpell) and (
        op.display is not None
        or source["regionType"] != "icon"
        or recipe_of(source) not in EXPIRY_LAYOUT
        or (op.spell is not None and op.spell in AURA_RECIPES)
    )


KEPT_ON_SWITCH = ("uid", "id", "width", "height", "xOffset", "yOffset", *catalogue.PROPERTY_IDS)


def check_icon_edit(original: Table, updated: Table, operations: tuple[Operation, ...]) -> None:
    """Only the keys each approved operation owns may differ. Existing elements stay intact."""
    check_icon(updated)
    allowed: set[str] = set()
    switching = any(isinstance(op, TrackSpell | TrackCooldown) for op in operations)
    if not switching and not cooldowns.is_cooldown(original):
        before = trigger_of(original)
        after = trigger_of(updated)
        change = any(isinstance(op, SetDuration | SetAuraFilters) for op in operations)
        if (
            change
            or duration.read(before)
            or duration.read(after)
            or aura_filters.read(before)
            or aura_filters.read(after)
        ):
            expected_trigger = dict(before)
            for op in operations:
                if isinstance(op, SetDuration):
                    expected_trigger.update(op.match_by_duration.fields())
                elif isinstance(op, SetAuraFilters):
                    aura_filters.write(
                        expected_trigger, None if op.aura_filters == "clear" else op.aura_filters
                    )
                elif isinstance(op, Caster):
                    aura_filters.set_caster(expected_trigger, op.caster == "mine")
                elif isinstance(op, Visibility):
                    expected_trigger["secretShowOn"] = SHOW[op.mode]
            if not equal(expected_trigger, after):
                raise AuraError(
                    "The duration filter or aura settings differ from the approved edit."
                )
    if not switching and not equal(
        trigger_of(original).get("auraRankSpellIDs", {}),
        trigger_of(updated).get("auraRankSpellIDs", {}),
    ):
        raise AuraError("The named aura filter changed unexpectedly.")
    retarget = next((op for op in operations if isinstance(op, SetItemSource)), None)
    if retarget and (
        switching
        or cooldowns.item_source(original) is None
        or cooldowns.item_source(updated) != retarget.source
    ):
        raise AuraError("The item source differs from the approved edit.")
    load_op = next((op for op in operations if isinstance(op, SetLoad)), None)
    if load_op or switching:
        expected = _edited_load(original, load_op) if load_op else as_table(original["load"])
        actual_load = as_table(updated["load"])
        if switching:
            expected = _player_flags({"load": expected})
            actual_load = _player_flags(updated)
        if not equal(expected, actual_load):
            raise AuraError("A load setting differs from the approved value.")
    for operation in operations:
        if isinstance(operation, SetDisplay):
            changes = presentation.patch(original, operation.display)
            if any(not equal(updated[key], value) for key, value in changes.items()):
                raise AuraError("A display setting differs from the approved value.")
            allowed.update(str(key) for key in changes)
            continue
        if isinstance(operation, TrackSpell | TrackCooldown) and (
            operation.display or original["regionType"] != "icon"
        ):
            allowed.update(
                str(key)
                for key in set(original) | set(updated)
                if key not in ("uid", "xOffset", "yOffset")
            )
            continue
        if isinstance(operation, Resize) and updated.get("regionType") == "text":
            allowed.add("fixedWidth")
        if isinstance(operation, SetProperties):
            catalogue.validate_properties(operation.properties)
            actual = icon_properties(updated)
            if any(actual[key] != value for key, value in operation.properties.items()):
                raise AuraError("A native icon property differs from the approved value.")
            allowed.update(operation.properties)
            continue
        allowed.update(
            {
                "resize": ("width", "height"),
                "set_screen_offset": ("xOffset", "yOffset"),
                "set_expiry_glow": ("conditions", "subRegions"),
                "set_visibility": ("conditions", "triggers"),
                "set_caster": ("triggers",),
                "set_duration": ("triggers",),
                "set_aura_filters": ("triggers",),
                "set_countdown": ("conditions", "subRegions", "cooldownTextDisabled"),
                "set_count_text": ("subRegions",),
                "set_red_countdown": ("conditions", "subRegions", "cooldownTextDisabled"),
                "track_spell": ("triggers", "load")
                if not full_switch(original, operation)
                else tuple(str(k) for k in (set(original) | set(updated)) - set(KEPT_ON_SWITCH)),
                "track_cooldown": tuple(
                    str(k) for k in (set(original) | set(updated)) - set(KEPT_ON_SWITCH)
                ),
                "set_cooldown_show": ("triggers",),
                "set_item_source": ("triggers", "subRegions"),
                "set_activation": ("triggers", "subRegions"),
                "set_inventory_count": ("triggers", "subRegions"),
                "set_load": ("load",),
                "set_texts": ("subRegions",),
            }[operation.op]
        )
    if not equal(
        {key: value for key, value in original.items() if key not in allowed},
        {key: value for key, value in updated.items() if key not in allowed},
    ):
        raise AuraError("Unexpected change outside the approved settings.")
    if (
        cooldowns.is_cooldown(original)
        and cooldowns.is_cooldown(updated)
        and not any(isinstance(op, TrackCooldown) for op in operations)
    ):
        # A visibility or activation change owns only part of the triggers table.
        requested = next((op for op in operations if isinstance(op, SetActivation)), None)
        target = requested.activation if requested else cooldowns.activation_of(original)
        count = next(
            (op.inventory_count for op in operations if isinstance(op, SetInventoryCount)),
            cooldowns.retarget_count(original, retarget.source)
            if retarget
            else cooldowns.inventory_count(original),
        )
        mode = next(
            (op.show for op in operations if isinstance(op, CooldownShow)), cooldowns.show(original)
        )
        if (
            (not retarget and cooldowns.identity(updated) != cooldowns.identity(original))
            or cooldowns.activation_of(updated) != target
            or cooldowns.inventory_count(updated) != count
            or cooldowns.show(updated) != mode
        ):
            raise AuraError("A cooldown trigger changed outside the approved settings.")
        expected = dict(original)
        _set_cooldown_inputs(expected, target, count)
        _cooldown_text(expected, operations)
        if not equal(updated["subRegions"], expected["subRegions"]) or (
            updated.get("cooldownTextDisabled") is not expected.get("cooldownTextDisabled")
        ):
            raise AuraError("A cooldown text layer changed outside the approved settings.")
        if retarget:
            entries = as_table(expected["triggers"])
            primary = cooldowns.retarget_trigger(original, retarget.source, cooldowns.show(updated))
            triggers = {**entries, 1: {**as_table(entries[1]), "trigger": primary}}
            if not equal(updated["triggers"], triggers):
                raise AuraError("An existing cooldown element changed unexpectedly.")
    if recipe_of(original) == "cooldown" or recipe_of(updated) == "cooldown":
        return  # check_icon verified the cooldown background and any count binding.
    if any(isinstance(op, TrackSpell) and full_switch(original, op) for op in operations):
        return  # A new draft switched to the spell layout; check_icon verified the result.
    previous = as_table(original["subRegions"])
    current = as_table(updated["subRegions"])
    timer_op = next((op for op in operations if isinstance(op, Countdown)), None)
    warning = next((op for op in operations if isinstance(op, WarningColor)), None)
    old_index = _timer_index(previous)
    if timer_op or warning:
        new_index = _timer_index(current)
        if new_index is None:
            if old_index or timer_op or (warning and warning.below_seconds):
                raise AuraError("The approved countdown is missing.")
        else:
            base = as_table(previous[old_index]) if old_index else countdown_text()
            approved = text_style.patch(base, timer_op) if timer_op else dict(base)
            if warning and warning.below_seconds:
                approved["text_visible"] = True
            if not equal(approved, current[new_index]):
                raise AuraError("Countdown text differs from the approved style.")
    toggled = {
        index
        for op in operations
        if isinstance(op, Texts)
        for kind, show in (("name", op.name), ("label", op.label))
        if show is not None
        for index in text_indices(previous, kind)  # type: ignore[arg-type]
    }
    for key, value in previous.items():
        if (timer_op or warning) and key == old_index:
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
