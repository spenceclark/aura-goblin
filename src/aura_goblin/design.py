"""Model-facing designs. Compile data into the same checked edits as the local editor."""

from typing import Annotated, Literal, Self, cast

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, WithJsonSchema, model_validator

from . import catalogue, cooldowns, duration, regions
from .aura_filters import AuraFilters
from .editing import (
    MAX_MEMBERS,
    AddAura,
    Arrange,
    Caster,
    CooldownShow,
    Countdown,
    CountText,
    Glow,
    MakeCopy,
    MemberEdit,
    Mode,
    Offset,
    Operation,
    Proposal,
    Rename,
    Reorder,
    Resize,
    SetActivation,
    SetAuraFilters,
    SetDisplay,
    SetDuration,
    SetInventoryCount,
    SetItemSource,
    SetLoad,
    SetProperties,
    Texts,
    TrackCooldown,
    TrackSpell,
    Visibility,
    WarningColor,
)
from .serialization import AuraError
from .spells import effect_names
from .text_style import TextStyle
from .validation import AuraType, DesignError, DisplayName, NodeId, SpellKey


class Spec(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Size(Spec):
    width: int = Field(gt=0, le=1024)
    height: int = Field(gt=0, le=1024)


class Position(Spec):
    """Offset of the first icon from screen centre, or of a member from its parent."""

    x: int = Field(description="Horizontal pixels, zero on centre line, positive right")
    y: int = Field(description="Vertical pixels, zero on centre line, positive up")


class Timer(TextStyle):
    """Partial countdown style. Colours are #RRGGBB. Only aura timers support red_below."""

    red_below: int | None = Field(
        default=None,
        ge=0,
        le=3600,
        description="Optional red countdown digits below a requested threshold in seconds. Leave unset unless requested. Zero clears.",
    )


def _checked(values: dict[str, bool | float]) -> dict[str, bool | float]:
    catalogue.validate_properties(values)
    return values


type Native = Annotated[
    dict[str, bool | float], AfterValidator(_checked), WithJsonSchema(catalogue.schema())
]


def _checked_load(values: dict[str, bool | Literal["clear"]]) -> dict[str, bool | Literal["clear"]]:
    catalogue.validate_load(values)
    return values


type Load = Annotated[
    dict[str, bool | Literal["clear"]],
    AfterValidator(_checked_load),
    WithJsonSchema(catalogue.load_schema()),
]


class NewDisplayName(Spec):
    display_name: DisplayName | None = Field(
        default=None,
        description="Short descriptive ForeverAuras list name for each new display.",
    )
    player_named: bool = Field(
        default=False,
        description="True only if the player explicitly chose this list name. Suggested names follow source changes.",
    )


class IconSettings(Spec):
    display: regions.Display | None = Field(
        default=None,
        description="Omit for an icon or to preserve. Bars and text use active auras or cooldowns. Icon effects and counts do not apply.",
    )
    size: Size | None = None
    native: Native | None = None
    load: Load | None = None


class Appearance(IconSettings):
    visibility: Mode | None = Field(
        default=None,
        description="active hides on expiry, always greys when absent, missing shows only absence",
    )
    glow_below: int | None = Field(
        default=None, ge=1, le=3600, description="Seconds remaining, strictly below"
    )
    countdown: Timer | None = None


class Aura(Appearance, NewDisplayName):
    """Track the spell's full aura coverage or select one listed effect."""

    type: Literal["aura"]
    aura_filters: AuraFilters | None = None
    spell: SpellKey
    aura_type: AuraType | None = None
    effect: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description="Match any of the spell's listed effects in one display, or restrict it to a named effect.",
    )
    unit: Literal["player", "target"]
    caster: Literal["mine", "any"]

    @model_validator(mode="after")
    def _check_effect(self) -> Self:
        if self.effect is not None and (
            self.unit != "target"
            or self.aura_type == "buff"
            or not effect_names(self.spell)
            or self.effect not in ("any", *effect_names(self.spell))
        ):
            raise ValueError("Choose an offered effect for this target spell.")
        return self

    @property
    def named_effect(self) -> str | None:
        """The full family is the native default. Only a specific filter needs a name."""
        return None if self.effect == "any" else self.effect


class DurationAura(Appearance, NewDisplayName):
    """Active aura by total duration and optional properties, without spell identity. Other effects can match."""

    type: Literal["duration_aura"]
    aura_filters: AuraFilters | None = None
    match_by_duration: duration.TotalDuration
    unit: Literal["player", "target"]
    aura_type: AuraType
    caster: Literal["mine", "any"]

    @property
    def spell(self) -> None:
        return None

    @model_validator(mode="after")
    def _active(self) -> Self:
        if self.visibility not in (None, "active"):
            raise ValueError("Total duration matching requires active visibility.")
        return self


class SpellSource(Spec):
    """A spell or ability in the player's spellbook."""

    type: Literal["spell"]
    spell: SpellKey


class Cooldown(IconSettings, NewDisplayName):
    """A timer for one source. Only spells support ready mode."""

    type: Literal["cooldown"]
    source: Annotated[
        SpellSource | cooldowns.Item | cooldowns.EquipmentSlot, Field(discriminator="type")
    ]
    show: cooldowns.Show
    countdown: TextStyle | None = Field(default=None, description="Remaining time on the icon")
    count_text: TextStyle | None = Field(
        default=None, description="Style of inventory_count digits"
    )
    inventory_count: cooldowns.ItemId | None = Field(
        default=None,
        description="Show bag quantity including zero on an icon. Omit display when using a count.",
    )
    activation: cooldowns.Activation | None = Field(
        default=None, description="Optional item requirements that hide the icon when unmet."
    )

    @model_validator(mode="before")
    @classmethod
    def _legacy_spell(cls, value: object) -> object:
        if not isinstance(value, dict):
            return value
        fields = cast(dict[str, object], value)
        if "spell" in fields and "source" not in fields:
            fields = fields.copy()
            fields["source"] = {"type": "spell", "spell": fields.pop("spell")}
        return fields

    @property
    def spell(self) -> SpellKey | None:
        return self.source.spell if isinstance(self.source, SpellSource) else None

    @property
    def item_source(self) -> cooldowns.ItemSource | None:
        return None if isinstance(self.source, SpellSource) else self.source

    @model_validator(mode="after")
    def _check_source(self) -> Self:
        if self.display and (self.countdown or self.count_text):
            raise ValueError("Count and countdown overlays require icons.")
        if self.count_text and self.inventory_count is None:
            raise ValueError("Count text requires an inventory count.")
        if self.item_source is not None and self.show == "ready":
            raise ValueError(cooldowns.ITEM_LIMITS)
        return self


Icon = Annotated[Aura | DurationAura | Cooldown, Field(discriminator="type")]


class Layout(Spec):
    """Omitted settings inherit the current layout. New layouts default to 4 px and 3 columns."""

    direction: Literal["row", "column", "grid"]
    spacing: int | None = Field(default=None, ge=0, le=200)
    columns: int | None = Field(default=None, ge=2, le=12)

    def arrange(self, current: Arrange | None = None) -> Arrange:
        defaults = current or Arrange(op="arrange", layout=self.direction)
        return Arrange(
            op="arrange",
            layout=self.direction,
            spacing=defaults.spacing if self.spacing is None else self.spacing,
            columns=self.columns or defaults.columns,
        )


class Create(Spec):
    """Build a display or HUD in order. Each entry can be an icon, bar or text."""

    type: Literal["create"]
    group_name: DisplayName | None = Field(
        default=None,
        description="Suggest a short name for the whole HUD when creating multiple displays.",
    )
    icons: list[Icon] = Field(min_length=1, max_length=MAX_MEMBERS - 1)
    position: Position | None = Field(
        default=None, description="Optional screen position override for the first icon or HUD."
    )
    layout: Layout | None = Field(default=None, description="Only for groups of two or more icons")


class Extend(Spec):
    """Append icons in the current layout. A supplied layout updates the whole group."""

    type: Literal["extend"]
    group_name: DisplayName | None = Field(
        default=None, description="Name a new group formed from a standalone display."
    )
    icons: list[Icon] = Field(
        min_length=1, max_length=5, description="One entry per additional display, in order."
    )
    layout: Layout | None = None


class Edit(Appearance):
    """Change only supplied settings on one existing display."""

    type: Literal["edit"]
    target: NodeId
    aura_filters: AuraFilters | Literal["clear"] | None = Field(
        default=None,
        description="Replace the full set of dispel and flag filters, clear them or omit to preserve. Independent of spell or duration.",
    )
    match_by_duration: duration.TotalDuration | None = Field(
        default=None,
        description="Replace exact spell IDs with total duration or change an existing duration. Keeps other filters. Active auras only. Other effects can match.",
    )
    display_name: DisplayName | None = Field(
        default=None,
        description="Only for a requested rename. Automatic names follow source changes.",
    )
    source: cooldowns.ItemSource | None = Field(
        default=None,
        description="Change an existing item or equipment timer. A matching inventory count follows a replacement item. Other counts and activation filters are preserved.",
    )
    position: Position | None = None
    caster: Literal["mine", "any"] | None = None
    show: cooldowns.Show | None = None
    count_text: TextStyle | None = Field(
        default=None, description="Style of existing or newly added inventory_count digits"
    )
    inventory_count: cooldowns.ItemId | Literal["clear"] | None = Field(
        default=None, description="Show bag quantity by item ID on a cooldown or clear the count."
    )
    activation: cooldowns.Activation | Literal["clear"] | None = Field(
        default=None, description="Replace visibility requirements, clear them or omit to preserve."
    )
    name: bool | None = Field(default=None, description="Spell name visibility")
    label: bool | None = Field(
        default=None, description="Other text visibility, excluding countdown"
    )


class Revise(Spec):
    """Edit existing HUD members together and optionally append new ones in the same review."""

    type: Literal["revise"]
    edits: list[Edit] = Field(
        min_length=1,
        max_length=MAX_MEMBERS,
        description="One edit per existing member by node ID. The group itself can only be renamed here.",
    )
    add: list[Icon] = Field(
        default_factory=list[Icon],
        max_length=5,
        description="Only new displays, appended in order.",
    )
    layout: Layout | None = None

    @model_validator(mode="after")
    def unique_targets(self) -> Self:
        if len({edit.target for edit in self.edits}) != len(self.edits):
            raise ValueError("Combine changes for each member in one edit.")
        return self


class ArrangeGroup(Spec):
    type: Literal["arrange"]
    layout: Layout


class MoveMember(Spec):
    type: Literal["reorder"]
    target: NodeId
    position: int = Field(ge=1, le=24, description="One-based member index")


class Copy(Spec):
    """Duplicate the entire document with new identities."""

    type: Literal["copy"]


Design = Annotated[
    Create | Extend | Edit | Revise | ArrangeGroup | MoveMember | Copy, Field(discriminator="type")
]


def _settings(icon: Icon | Edit, target: str = "root") -> tuple[MemberEdit, ...]:
    edits: list[MemberEdit] = []
    if isinstance(icon, Appearance) and icon.aura_filters:
        edits.append(
            SetAuraFilters(op="set_aura_filters", target=target, aura_filters=icon.aura_filters)
        )
    if icon.load:
        edits.append(SetLoad(op="set_load", target=target, load=icon.load))
    if icon.native:
        edits.append(SetProperties(op="set_properties", target=target, properties=icon.native))
    if icon.size:
        edits.append(
            Resize(op="resize", target=target, width=icon.size.width, height=icon.size.height)
        )
    if isinstance(icon, Appearance):
        if icon.visibility:
            edits.append(Visibility(op="set_visibility", target=target, mode=icon.visibility))
        if icon.glow_below is not None:
            edits.append(Glow(op="set_expiry_glow", target=target, below_seconds=icon.glow_below))
    if timer := icon.countdown:
        fields = timer.model_dump(exclude_none=True, include=set(TextStyle.model_fields))
        warning = timer.red_below if isinstance(timer, Timer) else None
        # Clearing colour alone must not create or unhide a timer.
        if fields or warning is None:
            edits.append(Countdown(op="set_countdown", target=target, **fields))
        if warning is not None:
            edits.append(WarningColor(op="set_red_countdown", target=target, below_seconds=warning))
    if isinstance(icon, Cooldown | Edit) and icon.count_text:
        edits.append(CountText(op="set_count_text", target=target, **icon.count_text.model_dump()))
    return tuple(edits)


def _member(icon: Icon, group_name: str | None = None) -> AddAura:
    if isinstance(icon, Cooldown):
        return AddAura(
            op="add_aura",
            display_name=icon.display_name,
            player_named=icon.player_named,
            group_name=group_name,
            spell=icon.spell,
            display=icon.display,
            source=icon.item_source,
            activation=icon.activation,
            inventory_count=icon.inventory_count,
            kind="cooldown",
            show=icon.show,
            settings=_settings(icon),
        )
    return AddAura(
        op="add_aura",
        display_name=icon.display_name,
        player_named=icon.player_named,
        group_name=group_name,
        spell=icon.spell,
        effect=icon.named_effect if isinstance(icon, Aura) else None,
        match_by_duration=icon.match_by_duration if isinstance(icon, DurationAura) else None,
        aura_type=icon.aura_type,
        display=icon.display,
        unit=icon.unit,
        caster=icon.caster,
        settings=_settings(icon),
    )


def compile_design(
    design: Design, revision: int, spells: set[str], layout: Arrange | None = None
) -> Proposal:
    operations: list[Operation] = []
    if isinstance(design, Create | Extend):
        if any(icon.spell is not None and icon.spell not in spells for icon in design.icons):
            raise AuraError("Choose a spell offered for this request or supply its exact ID.")
        members = design.icons
        if isinstance(design, Create):
            first, *members = design.icons
            if isinstance(first, Aura | DurationAura):
                operations.append(
                    TrackSpell(
                        op="track_spell",
                        display_name=first.display_name,
                        player_named=first.player_named,
                        spell=first.spell,
                        effect=first.named_effect if isinstance(first, Aura) else None,
                        match_by_duration=first.match_by_duration
                        if isinstance(first, DurationAura)
                        else None,
                        aura_type=first.aura_type,
                        unit=first.unit,
                        caster=first.caster,
                        display=first.display,
                    )
                )
            else:
                operations.append(
                    TrackCooldown(
                        op="track_cooldown",
                        display_name=first.display_name,
                        player_named=first.player_named,
                        spell=first.spell,
                        display=first.display,
                        source=first.item_source,
                        activation=first.activation,
                        inventory_count=first.inventory_count,
                        show=first.show,
                    )
                )
            operations.extend(_settings(first))
            if point := design.position:
                operations.append(Offset(op="set_screen_offset", x=point.x, y=point.y))
            if not members and design.layout:
                raise DesignError("A layout needs multiple displays.")
        operations.extend(
            _member(icon, design.group_name if i == 0 else None) for i, icon in enumerate(members)
        )
        if design.layout:
            operations.append(design.layout.arrange(layout if isinstance(design, Extend) else None))
        elif isinstance(design, Extend) and layout:
            operations.append(layout)
    elif isinstance(design, Revise):
        for edit in design.edits:
            operations.extend(compile_design(edit, revision, spells).operations)
        if design.add:
            extension = Extend(type="extend", icons=design.add, layout=design.layout)
            operations.extend(compile_design(extension, revision, spells, layout).operations)
        elif design.layout:
            operations.append(design.layout.arrange(layout))
        return Proposal(
            base_revision=revision,
            operations=tuple(operations),
            member_targets=tuple(edit.target for edit in design.edits),
        )
    elif isinstance(design, Edit):
        target = design.target
        if design.match_by_duration:
            operations.append(
                SetDuration(
                    op="set_duration", target=target, match_by_duration=design.match_by_duration
                )
            )
        if design.display_name and not design.source:
            operations.append(Rename(op="rename", target=target, display_name=design.display_name))
        if design.source:
            operations.append(
                SetItemSource(
                    op="set_item_source",
                    target=target,
                    source=design.source,
                    display_name=design.display_name,
                )
            )
        if design.display:
            operations.append(SetDisplay(op="set_display", target=target, display=design.display))
        operations.extend(_settings(design, target))
        if point := design.position:
            operations.append(Offset(op="set_screen_offset", target=target, x=point.x, y=point.y))
        if design.caster:
            operations.append(Caster(op="set_caster", target=target, caster=design.caster))
        if design.show:
            operations.append(CooldownShow(op="set_cooldown_show", target=target, show=design.show))
        if design.activation is not None:
            operations.append(
                SetActivation(
                    op="set_activation",
                    target=target,
                    activation=None if design.activation == "clear" else design.activation,
                )
            )
        if design.inventory_count is not None:
            operations.append(
                SetInventoryCount(
                    op="set_inventory_count",
                    target=target,
                    inventory_count=None
                    if design.inventory_count == "clear"
                    else design.inventory_count,
                )
            )
        if design.name is not None or design.label is not None:
            operations.append(
                Texts(op="set_texts", target=target, name=design.name, label=design.label)
            )
        if not operations:
            raise DesignError("Specify a setting to change.")
    elif isinstance(design, MoveMember):
        operations.append(Reorder(op="reorder", target=design.target, position=design.position))
    elif isinstance(design, ArrangeGroup):
        operations.append(design.layout.arrange(layout))
    else:
        operations.append(MakeCopy(op="make_copy"))
    return Proposal(base_revision=revision, operations=tuple(operations))
