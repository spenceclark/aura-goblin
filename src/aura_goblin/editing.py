"""Typed, copy-on-write edits for recognised ForeverAuras displays."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Literal, Self, cast

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, PlainSerializer, model_validator

from . import (
    aura_filters,
    borders,
    catalogue,
    class_load,
    cooldowns,
    duration,
    gamedata,
    icon_style,
    layouts,
    resources,
    text_style,
)
from . import conditions as ruleset
from . import regions as presentation
from .candidate import aura_frame, expiry_icon
from .codec import encode
from .compatibility import PACK, DisplayKind
from .custom_code import findings
from .document import Document, inspect
from .layouts import AURA_TIME_FORMATS, TIME_FORMAT, AuraTimeFormat, countdown_text
from .provenance import require_editable_format
from .serialization import AuraError, MutableTable, Table, Value, equal
from .spells import (
    NativeSelection,
    aura_label,
    check_ids,
    checked_aura_type,
    family,
    mapped_icon,
    native_selection,
    rank_icon,
)
from .spells import resolve as resolve_spell
from .validation import (
    AuraType,
    DesignError,
    DisplayName,
    Effect,
    Families,
    NodeId,
    SpellKey,
    UnsupportedBehaviour,
)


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
    below_seconds: Annotated[int, Field(gt=0, le=3600)] | Literal["clear"]


class MissingGlow(_Operation):
    op: Literal["set_missing_glow"]
    enabled: bool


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
    time_format: AuraTimeFormat | None = None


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


def _validate_match(op: TrackSpell | AddAura) -> None:
    if sum(v is not None for v in (op.spell, op.spells, op.match_by_duration)) != 1:
        raise ValueError("Choose one spell, a set of rank families or a duration filter.")
    if op.effect and op.spell is None:
        raise ValueError("Named effects require a single mapped spell.")
    if op.match_by_duration and not op.aura_type:
        raise ValueError("Duration matching needs a buff or debuff filter.")


class TrackSpell(_Operation):
    """Start an aura using spell matching or total duration. New drafts only."""

    op: Literal["track_spell"]
    display_name: DisplayName | None = None
    player_named: bool = False
    aura_type: AuraType | None = None
    spell: SpellKey | None = None
    match_by_duration: duration.TotalDuration | None = None
    spells: Families | None = None
    effect: Effect | None = None
    unit: Literal["player", "target"]
    caster: Literal["mine", "any"]
    display: presentation.Display | None = None

    @model_validator(mode="after")
    def _match(self) -> Self:
        _validate_match(self)
        return self


class SetAuraSource(_Operation):
    """Change only the identity filter on an existing Modern aura."""

    op: Literal["set_aura_source"]
    spell: SpellKey | None = None
    spells: Families | None = None
    effect: Effect | None = None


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
        if isinstance(self, AddAura) and self.kind == "resource":
            if not self.resource or not self.resource.kind or not self.display or self.spell:
                raise ValueError("Choose one resource and a bar or text display.")
            return self
        if isinstance(self, AddAura) and self.resource:
            raise ValueError("Resource settings need a resource display.")
        if isinstance(self, AddAura) and self.kind == "aura":
            _validate_match(self)
            return self
        if (self.spell is None) == (self.source is None):
            raise ValueError("Choose exactly one spell, item or equipment slot.")
        if self.display and self.inventory_count:
            raise ValueError("Inventory count overlays require icons.")
        return self


class TrackResource(_Operation):
    op: Literal["track_resource"]
    display_name: DisplayName | None = None
    player_named: bool = False
    display: presentation.Display
    resource: resources.ResourceSettings


class SetResource(_Operation):
    op: Literal["set_resource"]
    resource: resources.ResourceSettings


class TrackCooldown(_Tracking):
    """Turn a new draft into a cooldown display."""

    op: Literal["track_cooldown"]
    show: cooldowns.Show


class CooldownShow(_Operation):
    """When a cooldown icon shows: while on cooldown, when ready or always."""

    op: Literal["set_cooldown_show"]
    show: cooldowns.Show


class SetCooldownGrey(_Operation):
    """Select which state of the primary timer desaturates a cooldown icon."""

    op: Literal["set_cooldown_grey", "set_ready_grey"]
    when: cooldowns.GreyWhen

    @model_validator(mode="before")
    @classmethod
    def _saved_boolean(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        fields = cast(dict[str, object], value)
        if fields.get("op") == "set_ready_grey":
            fields = fields.copy()
            if type(fields.get("enabled")) is not bool or "when" in fields:
                raise ValueError("Invalid saved cooldown greying.")
            fields["op"] = "set_cooldown_grey"
            fields["when"] = "ready" if fields.pop("enabled") else "never"
        return fields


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


class SetIconStyle(_Operation):
    op: Literal["set_icon_style"]
    style: icon_style.IconStyle


class SetGlowStyle(_Operation):
    op: Literal["set_glow_style"]
    style: icon_style.GlowStyle


class SetConditions(_Operation):
    op: Literal["set_conditions"]
    conditions: ruleset.Rules


class SetBorder(_Operation):
    op: Literal["set_border"]
    border: borders.Border


class SetLoad(_Operation):
    """Apply partial player-state restrictions without changing Never load."""

    op: Literal["set_load"]
    load: _Changes[bool | class_load.ClassToken | Literal["clear"]]

    def __hash__(self) -> int:
        return hash((self.op, self.target, frozenset(self.load.items())))


MemberEdit = Annotated[
    Resize
    | Glow
    | MissingGlow
    | SetCooldownGrey
    | Countdown
    | CountText
    | Visibility
    | WarningColor
    | SetProperties
    | SetConditions
    | SetBorder
    | SetIconStyle
    | SetGlowStyle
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
    kind: Literal["aura", "cooldown", "resource"] = "aura"
    resource: resources.ResourceSettings | None = None
    spells: Families | None = None
    effect: Effect | None = None
    unit: Literal["player", "target"] = "player"
    caster: Literal["mine", "any"] = "any"
    show: cooldowns.Show = "always"
    settings: tuple[MemberEdit, ...] = Field(default=(), max_length=10)

    @model_validator(mode="after")
    def _item_cooldown(self) -> Self:
        if self.aura_type and self.kind != "aura":
            raise ValueError("Only auras have a buff or debuff filter.")
        if (self.effect or self.spells or self.match_by_duration) and self.kind != "aura":
            raise ValueError("Named effects, rank families and duration filters require an aura.")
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
    alignment: Literal["left", "center"] = "left"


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
    | MissingGlow
    | Visibility
    | Caster
    | Countdown
    | CountText
    | WarningColor
    | Texts
    | TrackSpell
    | SetAuraSource
    | SetDuration
    | SetAuraFilters
    | TrackCooldown
    | TrackResource
    | SetResource
    | CooldownShow
    | SetCooldownGrey
    | SetItemSource
    | SetActivation
    | SetInventoryCount
    | SetDisplay
    | SetProperties
    | SetConditions
    | SetBorder
    | SetIconStyle
    | SetGlowStyle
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
    "load": {k: {"multi": {}} for k in ("talent", "spec", "size", "class", "class_and_spec")},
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
    if region == "icon":
        icon_style.read(icon)
        expected = {**expected, **{k: icon[k] for k in icon_style.ROOT_KEYS if k in icon}}
    schema = icon.get("internalVersion")
    if type(schema) is int and schema > PACK.schema_version:
        # Only the display root is extensible. Trigger/condition/subregion layouts
        # must still match exactly before an edit can modify those structures.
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


_GLOW_ELEMENT: Table = {"type": "subglow", "glow": False, "glowType": "buttonOverlay"}


def _glow_indices(regions: Table) -> list[int]:
    return [
        i for i in range(1, len(regions) + 1) if as_table(regions.get(i)).get("type") == "subglow"
    ]


def _missing_glow(index: int) -> Table:
    return {
        "check": {"trigger": 1, "variable": "faAuraActive", "value": 0},
        "changes": {1: {"property": f"sub.{index}.glow", "value": True}},
    }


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
    if icon.get("regionType") != "icon":
        return None
    regions = as_table(icon.get("subRegions"))
    found = text_indices(regions, kind)
    if not found:
        return None
    return any(as_table(regions[i]).get("text_visible") is True for i in found)


def aura_time_format(icon: Table) -> AuraTimeFormat | None:
    if cooldowns.is_cooldown(icon) or icon.get("regionType") != "icon":
        return None
    regions = as_table(icon["subRegions"])
    if not (index := _timer_index(regions)):
        return None
    value = as_table(regions[index]).get(TIME_FORMAT)
    for name, code in AURA_TIME_FORMATS.items():
        if value is not None and equal(value, code):
            return name
    raise AuraError("Unsupported aura countdown format.")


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


def _aura_effects(icon: Table) -> tuple[int | float | None, int | float | None, bool]:
    regions = as_table(icon["subRegions"])
    glows = _glow_indices(regions)
    timer = _timer_index(regions)
    conditions = as_table(ruleset.split(icon)[0]["conditions"])
    late = red = None
    grey = missing = False
    for i in range(1, len(conditions) + 1):
        rule = as_table(conditions.get(i))
        if equal(rule, _GREY) and not grey:
            grey = True
            continue
        if glows and not missing and equal(rule, _missing_glow(glows[-1])):
            missing = True
            continue
        seconds = as_table(rule.get("check")).get("value")
        if isinstance(seconds, bool) or not isinstance(seconds, int | float) or seconds <= 0:
            raise AuraError("Invalid time threshold.")
        if glows and late is None and equal(rule, _condition(glows[0], seconds)):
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
    if missing and visibility(icon) == "active":
        raise AuraError("A missing glow needs a visible missing icon.")
    if len(glows) > 2 or (missing and late and len(glows) != 2):
        raise AuraError("Expiry and missing glows require separate elements.")
    return late, red, missing


def effects(icon: Table) -> tuple[int | float | None, int | float | None]:
    late, red, _ = _aura_effects(icon)
    return late, red


def glow_when_missing(icon: Table) -> bool:
    return _aura_effects(icon)[2]


def _aura_template(icon: Table) -> tuple[DisplayKind, Table] | None:
    """Rebuild a trusted layout from the trigger's matching strategy."""
    trigger = trigger_of(icon)
    total = duration.read(trigger)
    if trigger.get("secretUseRankSpellIDs"):
        selection = native_selection(trigger)
        if total or selection is None:
            return None
        template = aura_layout(
            selection.keys[0] if selection.kind == "effect" else None,
            "target" if trigger.get("unit") == "target" else "player",
            "mine" if aura_filters.native(trigger).get("PLAYER") else "any",
            selection.effects or None,
            aura_type_of(trigger),
            spells=selection.keys if selection.kind == "rank" else None,
        )
        return selection.kind, template
    stored = trigger.get("auraspellids", {})
    if not isinstance(stored, Mapping):
        return None
    values = [stored.get(i) for i in range(1, len(stored) + 1)]
    if not all(
        isinstance(v, str) and v.isascii() and v.isdigit() and len(v) <= 10 and v == str(int(v))
        for v in values
    ):
        return None
    ids = tuple(int(str(v)) for v in values)
    load = as_table(icon.get("load"))
    player_class = class_load.read(load)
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
    return "spell", as_table(inspect(made).original["d"])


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
    """Only the player-state filters and Never load survive a source switch."""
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
        if key == "class":
            for field in ("use_class", "class", "use_class_and_spec", "class_and_spec"):
                result.pop(field, None)
            if isinstance(value, str) and value != "clear":
                result.update(class_load.native(value))
            continue
        field = catalogue.load_field(key)
        if value == "clear":
            result.pop(field, None)
        else:
            result[field] = value
    return result


def _load_changes(old: Table, new: Table) -> list[str]:
    left, right = load_filters(old), load_filters(new)
    before, after = as_table(old["load"]), as_table(new["load"])
    prior = class_load.read(before)
    current = class_load.read(after)
    changes: list[str] = []
    if prior != current:
        changes.append(
            f"Player Class changed from {prior or 'unrestricted'} to {current or 'unrestricted'}."
        )
    elif before.get("use_class") and not after.get("use_class"):
        changes.append("Removed the inactive legacy class setting.")
    return changes + [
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
    """Validate the supported trigger and display layout. A group member may also carry its parent link."""
    trigger_kind(icon)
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


def player_debuff_notice(icon: Table, selection: NativeSelection | None) -> str:
    # FA can resolve a rank seed to same-name variants outside the spellbook.
    if selection and selection.kind == "rank":
        return PLAYER_DEBUFF_WARNING
    ids = selection.ids if selection else aura_ids(icon)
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


def trigger_kind(icon: Table) -> DisplayKind:
    """Validate the layout and classify its trigger from the exported settings."""
    if "parent" in icon:
        if not isinstance(icon["parent"], str):
            raise AuraError("Invalid parent link.")
        return trigger_kind({key: value for key, value in icon.items() if key != "parent"})
    _check_place(icon)
    icon, _ = ruleset.split(icon)
    if resources.is_resource(icon):
        display = presentation.display_of(icon)
        if not display or as_table(icon.get("conditions")):
            raise UnsupportedBehaviour(resources.LIMIT)
        source = resources.read(icon)
        expected_resource: MutableTable = layouts.icon(resources.label(source), None)
        expected_resource["triggers"] = resources.triggers(source)
        for key in ("id", "uid", "width", "height", "xOffset", "yOffset"):
            expected_resource[key] = icon[key]
        expected_resource["load"] = {
            **class_load.expected(as_table(icon["load"])),
            **_player_flags(icon),
        }
        if not _matches_display(icon, presentation.template(expected_resource, display, icon)):
            raise AuraError("Only recognised health and power layouts are editable.")
        return "resource"
    appearance = presentation.display_of(icon)
    properties = _stored_properties(icon) if appearance is None else {}
    border_layers = borders.styles(icon)
    if cooldowns.is_cooldown(icon):
        return _cooldown_kind(icon, properties, appearance)
    trigger = trigger_of(icon)
    total = duration.read(trigger)
    filters = aura_filters.read(trigger)
    if total:
        if visibility(icon) != "active":
            raise UnsupportedBehaviour("Total duration matching requires active visibility.")
    elif trigger.get("unit") == "player" and aura_type_of(trigger) == "debuff":
        # SecretAuraSingle.lua rejects NeedsMissing. Active matches still depend on
        # Blizzard_AuraContainerUtil.CanApplyIdentityCandidateFilters, even out of combat.
        if visibility(icon) != "active":
            raise UnsupportedBehaviour(
                "Player debuffs tracked by spell ID support only active visibility."
            )
        if as_table(icon.get("load")).get(catalogue.load_field("combat")) is True:
            raise UnsupportedBehaviour(
                "This editor blocks combat-only loading for player debuffs by spell ID. "
                + PLAYER_DEBUFF_WARNING
            )
    if appearance and visibility(icon) != "active":
        raise AuraError("Aura bars and text require an active aura.")
    regions = as_table(icon.get("subRegions"))
    conditions = as_table(icon.get("conditions"))
    if len(regions) > 6 + len(border_layers) or len(conditions) > 4:
        raise AuraError("Additional elements or conditions require review.")
    glows = _glow_indices(regions)
    timer = _timer_index(regions) if not appearance else None
    effects(icon)
    never_load(icon)
    unsupported = "Only tested buff and debuff layouts are editable. Custom or unknown settings require review."
    derived = _aura_template(icon)
    if derived is None:
        raise AuraError(unsupported)
    kind, compiled = derived
    # Retargeting preserves the original frame. Validate that frame separately
    # from the matching strategy and still compare every field below.
    template = aura_frame(
        "spell",
        None,
        trigger_of(compiled),
        labelled="growth" in as_table(icon.get("blizzardAuraDisplay")),
    )
    base = as_table(template["subRegions"])
    parts = [item for item in base.values() if as_table(item)["type"] != "subglow"]
    if timer is not None:
        timer_size(icon)
        actual = as_table(regions[timer])
        custom: Table = text_style.template(
            countdown_text(aura_format=aura_time_format(icon)), actual
        )
        if len(parts) == 1:
            parts.append(custom)
        else:
            parts[1] = custom
    overlays = borders.indexed(regions)
    for index in glows:
        layer = as_table(regions[index])
        icon_style.read_glow(layer)
        overlays[index] = layer
    for index in sorted(overlays):
        parts.insert(index - 1, overlays[index])
    expected: MutableTable = {**template, **properties}
    if timer:
        expected["cooldownTextDisabled"] = True
    tr: MutableTable = dict(trigger_of(template))
    if total:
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
    tr["secretShowOn"] = SHOW[visibility(icon)]
    if filters:
        aura_filters.write(tr, filters)
    for field in ("includeDispelTypes", "excludeDispelTypes", "nativeFilters"):
        if field in trigger and trigger[field] == {} and field not in tr:
            tr[field] = {}
    expected["triggers"] = {1: {"trigger": tr, "untrigger": {}}, "activeTriggerMode": 1}
    for key in ("uid", "id", "width", "height", "xOffset", "yOffset"):
        expected[key] = icon[key]
    expected["conditions"] = conditions
    expected["load"] = {**class_load.expected(as_table(icon["load"])), **_player_flags(icon)}
    if appearance:
        expected = presentation.template(expected, appearance, icon)
    else:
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
        return kind
    raise AuraError(unsupported)


def _check_place(icon: Table) -> None:
    for field in ("width", "height", "xOffset", "yOffset"):
        number = icon.get(field)
        if isinstance(number, bool) or not isinstance(number, int | float):
            raise AuraError("Invalid display dimensions or position.")
        if field in ("width", "height") and number <= 0:
            raise AuraError("Display dimensions must be positive.")


def _cooldown_kind(
    icon: Table, properties: dict[str, bool | float], appearance: presentation.Display | None
) -> DisplayKind:
    never_load(icon)
    template = cooldowns.template(icon)
    if template is not None:
        expected: MutableTable = {**template, **properties}
        for key in ("uid", "id", "width", "height", "xOffset", "yOffset"):
            expected[key] = icon[key]
        expected["load"] = {**class_load.expected(as_table(icon["load"])), **_player_flags(icon)}
        if appearance:
            if cooldowns.show(icon) == "ready" and not (
                isinstance(appearance, presentation.Text) and appearance.format == "name"
            ):
                raise UnsupportedBehaviour(
                    "A ready spell has no remaining timer. Choose name text or track the cooldown."
                )
            expected = presentation.template(expected, appearance, icon)
        else:
            if cooldowns.show(icon) == "always":
                expected["conditions"] = cooldowns.grey_conditions(cooldowns.grey_when(icon))
            layers = as_table(icon.get("subRegions"))
            actual = borders.without(layers)
            parts = dict(as_table(expected["subRegions"]))
            if 2 in parts:
                parts[2] = text_style.template(as_table(parts[2]), as_table(actual.get(2)))
            if (timer := _timer_index(actual)) is not None:
                parts[len(parts) + 1] = text_style.template(
                    countdown_text(), as_table(actual[timer])
                )
                expected["cooldownTextDisabled"] = True
            expected["subRegions"] = borders.reinsert(parts, layers)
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
        layers["count_text"] = text_style.read(as_table(regions[cooldowns.quantity_index(regions)]))
    return layers


def glow_indices(icon: Table) -> dict[str, int]:
    if icon.get("regionType") != "icon" or cooldowns.is_cooldown(icon):
        return {}
    parts = as_table(icon["subRegions"])
    indices = _glow_indices(parts)
    late, _, missing = _aura_effects(icon)
    active: dict[str, int] = {}
    if late and visibility(icon) != "missing":
        active["expiry"] = indices[0]
    if missing:
        active["missing"] = indices[-1]
    return active


def glow_styles(icon: Table) -> dict[str, icon_style.GlowStyle]:
    return {
        name: icon_style.read_glow(as_table(as_table(icon["subRegions"])[index]))
        for name, index in glow_indices(icon).items()
    }


def _style(icon: MutableTable, op: SetIconStyle | SetGlowStyle) -> None:
    if isinstance(op, SetIconStyle):
        icon_style.patch(icon, op.style)
        return
    targets = glow_indices(icon)
    target = op.style.target
    if (
        not targets
        or (target in ("expiry", "missing") and target not in targets)
        or (target == "both" and len(targets) != 2)
    ):
        raise UnsupportedBehaviour(
            "Enable the requested expiry or missing glow on an aura icon before styling it."
        )
    if len(targets) > 1 and not target:
        raise UnsupportedBehaviour("Choose the expiry glow, the missing glow or both.")
    layers = dict(as_table(icon["subRegions"]))
    for name, index in targets.items():
        if target in (None, "both", name):
            layers[index] = icon_style.patch_glow(as_table(layers[index]), op.style)
    icon["subRegions"] = layers


def describe_style(icon: Table, before: Table | None = None) -> list[str]:
    if icon.get("regionType") != "icon":
        return []
    changes = icon_style.describe(icon, before, cooldowns.is_cooldown(icon))
    prior = glow_styles(before) if before else {}
    for name, style in glow_styles(icon).items():
        if message := icon_style.describe_glow(name, style, prior.get(name)):
            changes.append(message)
    return changes


def describe_layers(icon: Table, before: Table | None = None) -> list[str]:
    previous = text_layers(before) if before else {}
    changes = borders.describe(icon, before) + describe_style(icon, before)
    for name, style in text_layers(icon).items():
        delta = text_style.differences(style, previous.get(name, TEXT_DEFAULTS[name]))
        if name == "countdown":
            if not cooldowns.is_cooldown(icon):
                current_format = aura_time_format(icon)
                prior_format = aura_time_format(before) if before else None
                if current_format != (prior_format or "compact"):
                    delta["time_format"] = current_format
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
    if icon.get("regionType") != "icon":
        return "Off"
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
    selection = native_selection(trigger)
    label = selection.label if selection else aura_label(aura_ids(icon))
    if (
        selection
        and selection.kind == "effect"
        and len(selection.effects) == len(PACK.effects[selection.keys[0]].names)
    ):
        label = f"any listed {label}"
    target = trigger.get("unit") == "target"
    if not target and aura_type_of(trigger) == "debuff":
        return (
            label + " as a debuff on yourself. " + player_debuff_notice(icon, selection).rstrip(".")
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
            presentation.describe_display(
                appearance, prior, resource=resources.is_resource(new)
            ).strip()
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
    if cooldowns.grey_when(old) != (when := cooldowns.grey_when(new)):
        changes.append(
            cooldowns.GREY_LABEL[when] if when != "never" else "Removed cooldown greying."
        )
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
    changes = _compare_base(old, new)
    previous = ruleset.split(old)[1]
    current = ruleset.split(new)[1]
    if previous == current:
        return changes
    return (*changes, *(ruleset.describe(current) or ["Cleared conditional effects."]))


def _compare_base(old: Table, new: Table) -> tuple[str, ...]:
    if resources.is_resource(new):
        current_resource = resources.read(new)
        previous_resource = resources.read(old) if resources.is_resource(old) else None
        details = (
            [resources.describe(current_resource, previous_resource)]
            if current_resource != previous_resource
            else []
        )
        return tuple(details + _place_changes(old, new))
    if resources.is_resource(old):
        return (f"Removed {resources.label(resources.read(old))}.", *_place_changes(old, new))
    if cooldowns.is_cooldown(new):
        return _compare_cooldowns(old, new)
    if cooldowns.is_cooldown(old):
        removed = ("Removed all item filters.",) if cooldowns.activation_of(old) else ()
        if cooldowns.inventory_count(old):
            removed += ("Removed the inventory count.",)
        if filters := aura_filters.read(trigger_of(new)):
            removed += (f"Aura filters now {filters.describe()}.",)
        return (
            f"Now tracks {_tracked(new)}.",
            *removed,
            *describe_style(new, old),
            *_place_changes(old, new),
        )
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
        if selection := native_selection(trigger_of(new)):
            if selection.kind == "rank":
                changes.append("ForeverAuras can also match same-name variants.")
        elif (
            not duration.read(trigger_of(new))
            and (ranks := family(aura_ids(new)))
            and len(ranks.ids) > 1
        ):
            changes.append(f"Matches all {len(ranks.ids)} listed ranks.")
    for label, a, b in (("Size", "width", "height"), ("Screen offset", "xOffset", "yOffset")):
        if (old[a], old[b]) != (new[a], new[b]):
            changes.append(f"{label} changed from ({old[a]}, {old[b]}) to ({new[a]}, {new[b]}).")
    if glow_when_missing(old) != glow_when_missing(new):
        changes.append(
            "Glow while the aura is missing."
            if glow_when_missing(new)
            else "Removed the missing aura glow."
        )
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


def _set_aura_source(trigger: MutableTable, op: SetAuraSource) -> None:
    """Derive only the identity fields. Keep every unrelated imported value."""
    made = aura_layout(
        op.spell,
        "target" if trigger["unit"] == "target" else "player",
        "any",
        op.effect,
        aura_type_of(trigger),
        spells=op.spells,
    )
    fresh = trigger_of(made)
    for key in (
        "secretUseRankSpellIDs",
        "auraRankSpellIDs",
        "secretUseSpellIDs",
        "auraspellids",
        "useExactSpellId",
        "secretUseTotal",
        "secretTotalOperator",
        "secretTotal",
    ):
        if key in fresh:
            trigger[key] = fresh[key]
        elif key != "useExactSpellId" or trigger.get(key) is not True:
            # Modernize can persist useExactSpellId=true on name filters as well.
            trigger.pop(key, None)


def resource_display(
    settings: resources.ResourceSettings, display: presentation.Display
) -> MutableTable:
    native = resources.triggers(settings)
    source = layouts.icon(resources.label(settings), None)
    source.update(uid=layouts.fresh_uid(), triggers=native)
    row = presentation.build(source, display)
    resources.bind(row, settings)
    return row


def _edit_resource(source: Table, operations: tuple[Operation, ...]) -> MutableTable:
    row = dict(source)
    for op in operations:
        if isinstance(op, SetResource):
            row = resources.patch(row, op.resource)
        elif isinstance(op, Resize):
            row["width"], row["height"] = op.width, op.height
            if row["regionType"] == "text":
                row["fixedWidth"] = op.width
        elif isinstance(op, Offset):
            row["xOffset"], row["yOffset"] = op.x, op.y
        elif isinstance(op, SetLoad):
            row["load"] = _edited_load(row, op)
        elif isinstance(op, SetDisplay):
            row.update(presentation.patch(row, op.display))
        else:
            raise UnsupportedBehaviour(resources.LIMIT)
    return row


def edit_icon(source: Table, operations: tuple[Operation, ...]) -> MutableTable:
    """Apply operations to a validated icon table. Targets are resolved by the caller."""
    icon = dict(source)
    if len({op.op for op in operations}) != len(operations):
        raise AuraError("Specify each edit only once per turn.")
    replacement = next((op for op in operations if isinstance(op, TrackResource)), None)
    if replacement:
        row = resource_display(replacement.resource, replacement.display)
        for field in ("uid", "xOffset", "yOffset"):
            row[field] = source[field]
        row["load"] = _with_load(row, source)
        return edit_icon(row, tuple(op for op in operations if op is not replacement))
    base, existing = ruleset.split(source)
    update = next((op for op in operations if isinstance(op, SetConditions)), None)
    if update or existing:
        other = tuple(op for op in operations if op is not update)
        changed = edit_icon(base, other) if other else base
        return ruleset.apply(changed, update.conditions if update else existing)
    if resources.is_resource(source):
        return _edit_resource(source, operations)
    if any(isinstance(op, SetResource) for op in operations):
        raise DesignError("Select an existing health or power display to change its resource.")
    style = next((op for op in operations if isinstance(op, SetIconStyle | SetGlowStyle)), None)
    if style:
        other = tuple(op for op in operations if op is not style)
        updated = edit_icon(source, other) if other else icon
        _style(updated, style)
        return updated
    border = next((op for op in operations if isinstance(op, SetBorder)), None)
    if border:
        # Resolve final text/glow indices first. A new frame always appends.
        other = tuple(op for op in operations if op is not border)
        updated = edit_icon(source, other) if other else icon
        if updated.get("regionType") != "icon":
            raise UnsupportedBehaviour("Border editing is available on icons only.")
        updated["subRegions"] = borders.patch(as_table(updated["subRegions"]), border.border)
        return updated
    appearance = presentation.display_of(source)
    track = next((op for op in operations if isinstance(op, TrackSpell | TrackCooldown)), None)
    if any(isinstance(op, SetAuraSource) for op in operations) and (
        track
        or cooldowns.is_cooldown(source)
        or any(isinstance(op, SetDuration) for op in operations)
    ):
        raise DesignError("Choose a single matching method on an existing aura.")
    if any(isinstance(op, SetDuration) for op in operations) and (
        track or trigger_kind(source) != "spell"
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
                    spells=track.spells,
                )
            )
        if track.display:
            fresh = presentation.build(fresh, track.display)
        for field in ("uid", "xOffset", "yOffset"):
            fresh[field] = source[field]
        fresh["load"] = _with_load(fresh, source)
        return edit_icon(fresh, tuple(op for op in operations if op is not track))
    if any(isinstance(op, MissingGlow) for op in operations) and (
        appearance
        or isinstance(track, TrackCooldown)
        or (not track and cooldowns.is_cooldown(source))
    ):
        raise UnsupportedBehaviour(
            "A missing aura glow needs a buff or debuff icon. "
            "AuraGoblin can’t add it to a bar, text or cooldown."
        )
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
                | SetAuraSource
                | SetDuration
                | SetAuraFilters
                | SetActivation
                | CooldownShow
                | SetItemSource,
            ):
                if isinstance(operation, Visibility):
                    raise UnsupportedBehaviour(
                        f"Visibility ‘{operation.mode}’ requires an aura icon. "
                        + presentation.AURA_TIMER_LIMIT
                    )
                if isinstance(operation, Countdown):
                    raise UnsupportedBehaviour(
                        "The countdown overlay is for icons. A timer bar already counts down. "
                        "Use its time label for digits or choose standalone remaining-time text."
                    )
                if isinstance(operation, WarningColor):
                    raise UnsupportedBehaviour(
                        "The red countdown shortcut requires an icon. Use a time condition on the bar’s time label or standalone remaining-time text."
                    )
                if isinstance(operation, Glow | SetGlowStyle):
                    raise UnsupportedBehaviour(
                        "AuraGoblin supports expiry glow on aura icons only."
                    )
                name = operation.op.removeprefix("set_").replace("_", " ")
                region = "a bar" if isinstance(appearance, presentation.Bar) else "standalone text"
                raise UnsupportedBehaviour(f"The {name} setting is unavailable on {region}.")
    elif any(isinstance(op, SetDisplay) for op in operations):
        raise DesignError("Select a supported progress bar or text display.")
    switch = next((op for op in operations if isinstance(op, TrackCooldown)), None)
    if switch or (cooldowns.is_cooldown(source) and not isinstance(track, TrackSpell)):
        return _edit_cooldown(source, operations, switch)
    if any(isinstance(op, SetCooldownGrey) for op in operations):
        raise UnsupportedBehaviour("Conditional greying requires a cooldown icon.")
    if any(isinstance(op, CooldownShow) for op in operations):
        raise UnsupportedBehaviour("Cooldown visibility requires a cooldown icon.")
    if any(isinstance(op, SetActivation) for op in operations):
        raise UnsupportedBehaviour("Item filters require a cooldown icon.")
    if any(isinstance(op, SetInventoryCount | CountText) for op in operations):
        raise UnsupportedBehaviour("Inventory counts require a cooldown icon.")
    regions = dict(as_table(icon["subRegions"]))
    late, red, missing = (
        _aura_effects(icon) if not cooldowns.is_cooldown(source) else (None, None, False)
    )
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
        elif isinstance(op, SetAuraSource):
            _set_aura_source(trigger, op)
        elif isinstance(op, SetAuraFilters):
            aura_filters.write(trigger, None if op.aura_filters == "clear" else op.aura_filters)
        elif isinstance(op, TrackSpell):
            made = aura_layout(
                op.spell,
                op.unit,
                op.caster,
                op.effect,
                op.aura_type,
                op.match_by_duration,
                spells=op.spells,
            )
            fresh = dict(trigger_of(made))
            if full_switch(source, op):
                # Another template: start from the spell layout at the same size and place.
                icon = {**made, **{k: source[k] for k in KEPT_ON_SWITCH if k in source}}
                regions = dict(as_table(icon["subRegions"]))
                late, red, missing = _aura_effects(icon)
            else:
                fresh["secretShowOn"] = trigger.get("secretShowOn", "showOnActive")
                if aura_type_of(trigger) == aura_type_of(fresh) and (
                    filters := aura_filters.read(trigger)
                ):
                    aura_filters.write(fresh, filters)
            trigger = fresh
            icon["load"] = _with_load(made, source)
        elif isinstance(op, Caster):
            aura_filters.set_caster(trigger, op.caster == "mine")
        elif isinstance(op, Glow):
            late = None if op.below_seconds == "clear" else op.below_seconds
        elif isinstance(op, MissingGlow):
            missing = op.enabled
        elif isinstance(op, WarningColor):
            red = op.below_seconds or None
    if missing and (
        duration.read(trigger)
        or (trigger.get("unit") == "player" and aura_type_of(trigger) == "debuff")
    ):
        raise UnsupportedBehaviour(
            "Player debuffs and duration-only matches support active visibility only. They cannot glow while missing."
        )
    if missing and trigger.get("secretShowOn") == SHOW["active"]:
        if any(isinstance(op, Visibility) for op in operations):
            if any(isinstance(op, MissingGlow) and op.enabled for op in operations):
                raise UnsupportedBehaviour(
                    "Glow when missing requires always or missing visibility."
                )
            missing = False
        else:
            trigger["secretShowOn"] = SHOW["always"]
    entries = as_table(icon["triggers"])
    icon["triggers"] = {**entries, 1: {**as_table(entries[1]), "trigger": trigger}}
    if appearance:
        return icon
    if visibility(icon) == "missing" and (
        any(
            (isinstance(op, Glow) and op.below_seconds != "clear")
            or (isinstance(op, WarningColor) and op.below_seconds)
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
            regions[timer] = countdown_text(aura_format="compact")
        text = dict(as_table(regions[timer]))
        if timer_op:
            text = text_style.patch(text, timer_op)
            if timer_op.time_format:
                text[TIME_FORMAT] = AURA_TIME_FORMATS[timer_op.time_format]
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
    if any(
        isinstance(op, Glow | MissingGlow | Visibility | Countdown | WarningColor)
        for op in operations
    ):
        rules: list[Table] = []
        # TimedGlowHolder clips its own layer. Keep the missing sample independent.
        glows = _glow_indices(regions)
        while len(glows) < int(bool(late)) + int(missing):
            glows.append(len(regions) + 1)
            regions[glows[-1]] = _GLOW_ELEMENT
            if (
                len(glows) == 2
                and not cooldowns.is_cooldown(source)
                and glow_when_missing(source)
                and not glow_threshold(source)
            ):
                # A lone missing glow moves to the last slot when adding expiry.
                regions[glows[0]], regions[glows[-1]] = regions[glows[-1]], regions[glows[0]]
        if late:
            rules.append(_condition(glows[0], late))
        if red and timer:
            rules.append(_condition(timer, red, red=True))
        if visibility(icon) == "always":
            rules.append(_GREY)
        if missing:
            rules.append(_missing_glow(glows[-1]))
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
        old_text = dict(as_table(regions[cooldowns.quantity_index(regions)]))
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
        icon["subRegions"] = borders.reinsert(parts, regions)


def _cooldown_text(icon: MutableTable, operations: tuple[Operation, ...]) -> None:
    """Style only the final resolved tokens, after activation and quantity rebinding."""
    for op in operations:
        if not isinstance(op, Countdown | CountText):
            continue
        parts = dict(as_table(icon["subRegions"]))
        if isinstance(op, Countdown):
            if op.time_format:
                raise UnsupportedBehaviour("This time format requires a buff or debuff icon.")
            index = _timer_index(parts) or len(parts) + 1
            if index not in parts:
                parts[index] = countdown_text()
            icon["cooldownTextDisabled"] = True
        else:
            if cooldowns.inventory_count(icon) is None:
                raise DesignError("Count text requires an inventory count on this icon.")
            index = cooldowns.quantity_index(parts)
        parts[index] = text_style.patch(as_table(parts[index]), op)
        icon["subRegions"] = parts


def _grey_when(
    icon: Table, operations: tuple[Operation, ...], show: cooldowns.Show
) -> cooldowns.GreyWhen:
    requested = next((op for op in operations if isinstance(op, SetCooldownGrey)), None)
    if requested:
        if requested.when != "never" and show != "always":
            raise DesignError("Conditional greying requires an always-visible cooldown icon.")
        return requested.when
    return cooldowns.grey_when(icon) if show == "always" else "never"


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
        elif not isinstance(
            op, TrackCooldown | SetItemSource | Countdown | CountText | SetCooldownGrey
        ):
            raise UnsupportedBehaviour(
                "Cooldown icons support countdown and inventory text styles. Aura expiry effects require a buff or debuff."
            )
    if show == "ready" and cooldowns.item_source(icon):
        raise AuraError(cooldowns.ITEM_LIMITS)
    if icon["regionType"] == "icon":
        icon["conditions"] = cooldowns.grey_conditions(_grey_when(icon, operations, show))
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


def aura_layout(
    spell: str | None,
    unit: str,
    caster: str,
    effect: str | tuple[str, ...] | None = None,
    aura_type: AuraType | None = None,
    match_by_duration: duration.TotalDuration | None = None,
    *,
    spells: tuple[str, ...] | None = None,
) -> Table:
    """Build a Modern aura with one matching strategy."""
    if spells is not None:
        if spell or effect or match_by_duration:
            raise DesignError("Choose either rank families or another matching method.")
        paste = rank_icon(
            spells, target=unit == "target", own_only=caster == "mine", aura_type=aura_type
        )
        return as_table(inspect(paste).original["d"])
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
    if spell in PACK.effects:
        paste = mapped_icon(
            spell, effect, target=unit == "target", own_only=caster == "mine", aura_type=aura_type
        )
        return as_table(inspect(paste).original["d"])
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


def full_switch(source: Table, op: TrackSpell) -> bool:
    """Preserve the whole presentation when the two trigger layouts agree."""
    if op.display is not None or source["regionType"] != "icon" or cooldowns.is_cooldown(source):
        return True
    trigger = trigger_of(source)
    # A native rank/name layout includes a styled unit label alongside the spell name.
    labelled = "growth" in as_table(source.get("blizzardAuraDisplay"))
    needs_labels = op.spells is not None or op.spell in PACK.effects
    return labelled != needs_labels or (labelled and trigger.get("unit") != op.unit)


KEPT_ON_SWITCH = (
    "uid",
    "id",
    "width",
    "height",
    "xOffset",
    "yOffset",
    *catalogue.PROPERTY_IDS,
    *(k for k in icon_style.ROOT_KEYS if k != "inverse"),
)


def check_icon_edit(original: Table, updated: Table, operations: tuple[Operation, ...]) -> None:
    """Only the keys each approved operation owns may differ. Existing elements stay intact."""
    check_icon(updated)
    if resources.is_resource(original) or resources.is_resource(updated):
        if not equal(updated, edit_icon(original, operations)):
            raise AuraError("The resource display differs from the approved edit.")
        return
    base_row, existing = ruleset.split(original)
    changed, actual = ruleset.split(updated)
    update = next((op for op in operations if isinstance(op, SetConditions)), None)
    if update or existing or actual:
        if actual != (update.conditions if update else existing):
            raise AuraError("The display differs from the approved conditions.")
        other = tuple(op for op in operations if op is not update)
        if other:
            check_icon_edit(base_row, changed, other)
        elif not equal(base_row, changed):
            raise AuraError("Only the approved conditions may change.")
        return
    style = next((op for op in operations if isinstance(op, SetIconStyle | SetGlowStyle)), None)
    if style:
        other = tuple(op for op in operations if op is not style)
        base = edit_icon(original, other) if other else original
        expected = dict(base)
        _style(expected, style)
        if not equal(updated, expected):
            raise AuraError("The icon differs from the approved appearance edit.")
        if other:
            check_icon_edit(original, base, other)
        return
    border = next((op for op in operations if isinstance(op, SetBorder)), None)
    if border:
        other = tuple(op for op in operations if op is not border)
        base = edit_icon(original, other) if other else original
        expected_parts = borders.patch(as_table(base["subRegions"]), border.border)
        if not equal(updated, {**base, "subRegions": expected_parts}):
            raise AuraError("The icon differs from the approved border edit.")
        if other:
            check_icon_edit(original, base, other)
        return
    allowed: set[str] = set()
    switching = any(isinstance(op, TrackSpell | TrackCooldown) for op in operations)
    aura_change = any(isinstance(op, SetAuraSource) for op in operations)
    if not switching and not cooldowns.is_cooldown(original):
        before = trigger_of(original)
        after = trigger_of(updated)
        change = any(
            isinstance(op, SetDuration | SetAuraFilters | MissingGlow) for op in operations
        )
        if (
            change
            or aura_change
            or duration.read(before)
            or duration.read(after)
            or aura_filters.read(before)
            or aura_filters.read(after)
        ):
            expected_trigger = dict(before)
            for op in operations:
                if isinstance(op, SetDuration):
                    expected_trigger.update(op.match_by_duration.fields())
                elif isinstance(op, SetAuraSource):
                    _set_aura_source(expected_trigger, op)
                elif isinstance(op, SetAuraFilters):
                    aura_filters.write(
                        expected_trigger, None if op.aura_filters == "clear" else op.aura_filters
                    )
                elif isinstance(op, Caster):
                    aura_filters.set_caster(expected_trigger, op.caster == "mine")
                elif isinstance(op, Visibility):
                    expected_trigger["secretShowOn"] = SHOW[op.mode]
            if (
                any(isinstance(op, MissingGlow) and op.enabled for op in operations)
                and not any(isinstance(op, Visibility) for op in operations)
                and visibility(original) == "active"
            ):
                expected_trigger["secretShowOn"] = SHOW["always"]
            if not equal(expected_trigger, after):
                raise AuraError(
                    "The duration filter or aura settings differ from the approved edit."
                )
            if aura_change:
                entries = as_table(original["triggers"])
                expected_entries = {
                    **entries,
                    1: {**as_table(entries[1]), "trigger": expected_trigger},
                }
                if not equal(expected_entries, updated["triggers"]):
                    raise AuraError("An existing aura element changed unexpectedly.")
    track = next((op for op in operations if isinstance(op, TrackSpell)), None)
    if track:
        selected = native_selection(trigger_of(updated))
        if track.spells is not None:
            if not selected or selected.kind != "rank" or selected.keys != track.spells:
                raise AuraError("The spell families differ from the approved edit.")
        elif track.spell is not None and track.spell in PACK.effects:
            names = track.effect
            if names is None or names == "any":
                names = tuple(PACK.effects[track.spell].names)
            elif isinstance(names, str):
                names = (names,)
            if not selected or selected.keys != (track.spell,) or selected.effects != names:
                raise AuraError("The named effects differ from the approved edit.")
        elif selected:
            raise AuraError("Unexpected named aura filter.")
    elif (
        not switching
        and not aura_change
        and not equal(
            trigger_of(original).get("auraRankSpellIDs", {}),
            trigger_of(updated).get("auraRankSpellIDs", {}),
        )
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
            if (
                load_op
                and "class" in load_op.load
                and class_load.read(expected) != class_load.read(actual_load)
            ):
                raise AuraError("The player class differs from the approved edit.")
            expected = _player_flags({"load": expected})
            actual_load = _player_flags(updated)
        if not equal(expected, actual_load):
            raise AuraError("A load setting differs from the approved value.")
    for operation in operations:
        if isinstance(operation, SetDisplay):
            changes = presentation.patch(original, operation.display)
            if any(
                key not in updated or not equal(updated[key], value)
                for key, value in changes.items()
            ):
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
                "set_missing_glow": ("conditions", "subRegions", "triggers"),
                "set_visibility": ("conditions", "triggers"),
                "set_caster": ("triggers",),
                "set_duration": ("triggers",),
                "set_aura_source": ("triggers",),
                "set_aura_filters": ("triggers",),
                "set_countdown": ("conditions", "subRegions", "cooldownTextDisabled"),
                "set_count_text": ("subRegions",),
                "set_red_countdown": ("conditions", "subRegions", "cooldownTextDisabled"),
                "track_spell": ("triggers", "load")
                if not isinstance(operation, TrackSpell) or not full_switch(original, operation)
                else tuple(str(k) for k in (set(original) | set(updated)) - set(KEPT_ON_SWITCH)),
                "track_cooldown": tuple(
                    str(k) for k in (set(original) | set(updated)) - set(KEPT_ON_SWITCH)
                ),
                "set_cooldown_show": ("triggers", "conditions"),
                "set_cooldown_grey": ("conditions",),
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
        visibility_edit = next((op for op in operations if isinstance(op, CooldownShow)), None)
        mode = visibility_edit.show if visibility_edit else cooldowns.show(original)
        if cooldowns.grey_when(updated) != _grey_when(original, operations, mode):
            raise AuraError("Cooldown greying differs from the approved edit.")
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
        for op in operations:
            if isinstance(op, SetDisplay):
                expected.update(presentation.patch(original, op.display))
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
    if updated["regionType"] != "icon":
        return  # SetDisplay checks the exact patch including any bound text layers.
    if cooldowns.is_cooldown(original) or cooldowns.is_cooldown(updated):
        return  # check_icon verified the cooldown background and any count binding.
    if any(isinstance(op, TrackSpell) and full_switch(original, op) for op in operations):
        return  # A new draft switched to the spell layout; check_icon verified the result.
    reminder = next((op for op in operations if isinstance(op, MissingGlow)), None)
    expected_missing = (
        reminder.enabled
        if reminder
        else (glow_when_missing(original) and visibility(updated) != "active")
    )
    if glow_when_missing(updated) != expected_missing:
        raise AuraError("The missing aura glow differs from the approved settings.")
    expiry = next((op for op in operations if isinstance(op, Glow)), None)
    expected_expiry = expiry.below_seconds if expiry else glow_threshold(original)
    if glow_threshold(updated) != (None if expected_expiry == "clear" else expected_expiry):
        raise AuraError("The expiry glow differs from the approved settings.")
    previous = as_table(original["subRegions"])
    current = as_table(updated["subRegions"])
    if not equal({**borders.indexed(previous)}, {**borders.indexed(current)}):
        raise AuraError("An existing border changed without approval.")
    timer_op = next((op for op in operations if isinstance(op, Countdown)), None)
    warning = next((op for op in operations if isinstance(op, WarningColor)), None)
    old_index = _timer_index(previous)
    if timer_op or warning:
        new_index = _timer_index(current)
        if new_index is None:
            if old_index or timer_op or (warning and warning.below_seconds):
                raise AuraError("The approved countdown is missing.")
        else:
            base = (
                as_table(previous[old_index])
                if old_index
                else countdown_text(aura_format="compact")
            )
            approved = text_style.patch(base, timer_op) if timer_op else dict(base)
            if timer_op and timer_op.time_format:
                approved[TIME_FORMAT] = AURA_TIME_FORMATS[timer_op.time_format]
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
    old_glows, new_glows = _glow_indices(previous), _glow_indices(current)
    if len(new_glows) < len(old_glows):
        raise AuraError("An existing glow was removed.")
    moved_missing = (
        len(old_glows) == 1
        and len(new_glows) == 2
        and glow_when_missing(original)
        and not glow_threshold(original)
    )
    for index in new_glows[len(old_glows) :]:
        wanted = previous[old_glows[0]] if moved_missing else _GLOW_ELEMENT
        if not equal(current[index], wanted):
            raise AuraError("An added glow differs from the approved settings.")
    for key, value in previous.items():
        if moved_missing and key == old_glows[0]:
            value = _GLOW_ELEMENT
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
