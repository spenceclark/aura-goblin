"""Model-facing designs. Compile data into the same checked edits as the local editor."""

from typing import Annotated, Literal, Self, cast

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, WithJsonSchema, model_validator

from . import borders, catalogue, class_load, cooldowns, duration, regions
from . import icon_style as styles
from .aura_filters import AuraFilters
from .compatibility import PACK
from .conditions import ResourceRules, Rules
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
    MissingGlow,
    Mode,
    Offset,
    Operation,
    Proposal,
    Rename,
    Reorder,
    Resize,
    SetActivation,
    SetAuraFilters,
    SetAuraSource,
    SetBorder,
    SetConditions,
    SetCooldownGrey,
    SetDisplay,
    SetDuration,
    SetGlowStyle,
    SetIconStyle,
    SetInventoryCount,
    SetItemSource,
    SetLoad,
    SetProperties,
    SetResource,
    Texts,
    TrackCooldown,
    TrackResource,
    TrackSpell,
    Visibility,
    WarningColor,
)
from .layouts import AuraTimeFormat
from .resources import ResourceSettings
from .serialization import AuraError
from .spells import by_key, effect_names
from .text_style import TextStyle
from .validation import AuraType, DesignError, DisplayName, Effect, Families, NodeId, SpellKey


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

    time_format: AuraTimeFormat | None = Field(
        default=None,
        description="Aura icons only. Compact uses minutes and hours for long durations. Seconds shows total seconds. Omit to preserve the current format.",
    )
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


def _checked_load(
    values: dict[str, bool | class_load.ClassToken | Literal["clear"]],
) -> dict[str, bool | class_load.ClassToken | Literal["clear"]]:
    catalogue.validate_load(values)
    return values


type Load = Annotated[
    dict[str, bool | class_load.ClassToken | Literal["clear"]],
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
    conditions: Rules | None = Field(
        default=None,
        description="Ordered effects, last matching change wins. Omit to preserve, [] clears this list only. Independent of glow, grey_when and red_below. Time thresholds only style aura %p digits (add countdown or bar time_text). State checks style present/missing auras or always-shown ready/on_cooldown timers.",
    )
    display: regions.Display | None = Field(
        default=None,
        description="Omit for an icon or to preserve. One active aura or cooldown per timer display. Bars use time_text instead of icon countdown.",
    )
    size: Size | None = None
    native: Native | None = None
    border: borders.Border | None = None
    icon_style: styles.IconStyle | None = None
    load: Load | None = None


class Appearance(IconSettings):
    glow_style: styles.GlowStyle | None = None
    visibility: Mode | None = Field(
        default=None,
        description="active hides on expiry, always greys when absent, missing shows only absence",
    )
    glow_below: Annotated[int, Field(ge=1, le=3600)] | Literal["clear"] | None = Field(
        default=None,
        description="Expiry glow only while active and below this many seconds. Use clear to remove it.",
    )
    countdown: Timer | None = Field(
        default=None, description="Icon digits only. Bars count down automatically."
    )


class _AuraSource(Spec):
    spell: SpellKey | None = None
    spells: Families | None = None
    effect: Effect | None = None

    @model_validator(mode="after")
    def _check_effect(self) -> Self:
        if isinstance(self, Edit) and not (self.spell or self.spells or self.effect):
            return self
        if (self.spell is None) == (self.spells is None):
            raise ValueError("Choose one spell or a list of rank families.")
        if self.spells and any(key not in by_key() or key in PACK.effects for key in self.spells):
            raise ValueError("Choose rank families from the spell catalogue.")
        if isinstance(self, Edit) and (self.source or self.match_by_duration):
            raise ValueError("Choose one aura source, total duration or item source.")
        if self.effect is not None:
            if not self.spell or self.spell not in PACK.effects:
                raise ValueError("Choose a cast with named effects.")
            group = PACK.effects[self.spell]
            names = (self.effect,) if isinstance(self.effect, str) else self.effect
            if (
                isinstance(self, Aura)
                and (
                    self.unit != group.unit
                    or self.aura_type
                    not in (None, "debuff" if group.filter == "HARMFUL" else "buff")
                )
                or self.effect != "any"
                and not set(names) <= set(effect_names(self.spell))
            ):
                raise ValueError("Choose an offered effect and its listed unit and aura type.")
        return self

    @property
    def named_effect(self) -> Effect | None:
        """Omission selects the whole effect family."""
        return None if self.effect == "any" else self.effect


class _MissingReminder(Spec):
    glow_when_missing: bool | None = Field(
        default=None,
        description="Glow throughout absence, independently of expiry. Aura icons only. Use always for a permanent icon or missing to hide while active. False removes this glow.",
    )


class Aura(Appearance, NewDisplayName, _AuraSource, _MissingReminder):
    """Match one spell, any of several rank families, or a cast's named effects."""

    type: Literal["aura"]
    aura_filters: AuraFilters | None = None
    aura_type: AuraType | None = None
    unit: Literal["player", "target"]
    caster: Literal["mine", "any"] = "any"


class DurationAura(Appearance, NewDisplayName):
    """Active aura by total duration and optional properties, without spell identity. Other effects can match."""

    type: Literal["duration_aura"]
    aura_filters: AuraFilters | None = None
    match_by_duration: duration.TotalDuration
    unit: Literal["player", "target"]
    aura_type: AuraType
    caster: Literal["mine", "any"] = "any"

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


class _CooldownColour(Spec):
    grey_when: cooldowns.GreyWhen | None = Field(
        default=None,
        description="Cooldown icons only. on_cooldown = coloured when ready, grey while cooling down. ready = grey when ready, coloured while cooling down. never = always coloured. Omit to preserve.",
    )

    @model_validator(mode="before")
    @classmethod
    def _legacy_grey(cls, value: object) -> object:
        """Decode previously saved designs without offering the old boolean to the model."""
        if not isinstance(value, dict):
            return value
        fields = cast(dict[str, object], value)
        if "grey_when_ready" in fields and "grey_when" not in fields:
            fields = fields.copy()
            enabled = fields.pop("grey_when_ready")
            if type(enabled) is bool:
                fields["grey_when"] = "ready" if enabled else "never"
            elif enabled is not None:
                raise ValueError("Invalid legacy cooldown greying setting.")
        return fields


class Cooldown(IconSettings, NewDisplayName, _CooldownColour):
    """A timer for one source. Only spells support ready mode."""

    type: Literal["cooldown"]
    source: Annotated[
        SpellSource | cooldowns.Item | cooldowns.EquipmentSlot, Field(discriminator="type")
    ]
    show: cooldowns.Show = Field(description="Visibility. Use always for conditional greying.")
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
        if self.grey_when not in (None, "never") and (self.display or self.show != "always"):
            raise ValueError("Conditional greying requires an always-visible cooldown icon.")
        if self.display and (self.countdown or self.count_text):
            raise ValueError("Count and countdown overlays require icons.")
        if self.count_text and self.inventory_count is None:
            raise ValueError("Count text requires an inventory count.")
        if self.item_source is not None and self.show == "ready":
            raise ValueError(cooldowns.ITEM_LIMITS)
        return self


class Resource(NewDisplayName):
    """Native health or power. Choose a bar or standalone text. Use resource.value for numeric content."""

    type: Literal["resource"]
    resource: ResourceSettings
    conditions: ResourceRules | None = Field(
        default=None,
        description="Ordered resource thresholds. Last matching change wins for each property. Targets in combat require resource_percent.",
    )
    display: Annotated[regions.ResourceBar | regions.ResourceText, Field(discriminator="type")]
    size: Size | None = None
    load: Load | None = None

    def style(self) -> regions.Display:
        model = regions.Bar if isinstance(self.display, regions.ResourceBar) else regions.Text
        return model.model_validate(self.display.model_dump(exclude_none=True))

    @model_validator(mode="after")
    def _kind(self) -> Self:
        if not self.resource.kind:
            raise ValueError("Choose a resource kind.")
        return self


Icon = Annotated[Aura | DurationAura | Cooldown | Resource, Field(discriminator="type")]


class Layout(Spec):
    """Use grid for multiple rows. Omitted settings inherit or default to 4 px and 3 columns."""

    direction: Literal["row", "column", "grid"] = Field(
        description="row = one horizontal line, column = one vertical line, grid = wrap after columns icons."
    )
    spacing: int | None = Field(
        default=None, ge=0, le=200, description="Edge gap in pixels. Zero makes icons touch."
    )
    columns: int | None = Field(
        default=None, ge=2, le=12, description="Number of icons in the first grid row."
    )
    alignment: Literal["left", "center"] | None = Field(
        default=None,
        description="Grid rows align left by default. Center narrower rows without adding gaps or manual offsets.",
    )

    @model_validator(mode="after")
    def grid_options(self) -> Self:
        if self.direction != "grid" and (self.alignment is not None or self.columns is not None):
            raise ValueError("Only grids have columns and row alignment.")
        return self

    def arrange(self, current: Arrange | None = None) -> Arrange:
        defaults = current or Arrange(op="arrange", layout=self.direction)
        return Arrange(
            op="arrange",
            layout=self.direction,
            spacing=defaults.spacing if self.spacing is None else self.spacing,
            columns=self.columns or defaults.columns,
            alignment=(self.alignment or defaults.alignment)
            if self.direction == "grid"
            else "left",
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
    layout: Layout | None = Field(
        default=None,
        description="Group geometry. Multiple rows need direction=grid and columns equal to the top row length. Use alignment=center for centred rows.",
    )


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


class Edit(Appearance, _AuraSource, _CooldownColour, _MissingReminder):
    """Change only supplied settings on one existing display."""

    type: Literal["edit"]
    target: NodeId
    resource: ResourceSettings | None = None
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
    show: cooldowns.Show | None = Field(default=None, description="Cooldown visibility only.")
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
    layout: Layout | None = Field(
        default=None,
        description="Positions all members. Use grid alignment=center to centre shorter rows. Omit individual edit positions when using a layout.",
    )

    @model_validator(mode="after")
    def unique_targets(self) -> Self:
        if len({edit.target for edit in self.edits}) != len(self.edits):
            raise ValueError("Combine changes for each member in one edit.")
        return self


class ArrangeGroup(Spec):
    """Change only the group layout. For centred rows choose grid with alignment=center."""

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
    if icon.conditions is not None:
        edits.append(SetConditions(op="set_conditions", target=target, conditions=icon.conditions))
    if isinstance(icon, Resource):
        if icon.load:
            edits.append(SetLoad(op="set_load", target=target, load=icon.load))
        if icon.size:
            edits.append(
                Resize(op="resize", target=target, width=icon.size.width, height=icon.size.height)
            )
        return tuple(edits)
    if isinstance(icon, Appearance) and icon.aura_filters:
        edits.append(
            SetAuraFilters(op="set_aura_filters", target=target, aura_filters=icon.aura_filters)
        )
    if icon.load:
        edits.append(SetLoad(op="set_load", target=target, load=icon.load))
    if icon.native:
        edits.append(SetProperties(op="set_properties", target=target, properties=icon.native))
    if icon.icon_style:
        edits.append(SetIconStyle(op="set_icon_style", target=target, style=icon.icon_style))
    if isinstance(icon, Appearance) and icon.glow_style:
        edits.append(SetGlowStyle(op="set_glow_style", target=target, style=icon.glow_style))
    if icon.border:
        edits.append(SetBorder(op="set_border", target=target, border=icon.border))
    if icon.size:
        edits.append(
            Resize(op="resize", target=target, width=icon.size.width, height=icon.size.height)
        )
    if isinstance(icon, Appearance):
        if icon.visibility:
            edits.append(Visibility(op="set_visibility", target=target, mode=icon.visibility))
        if icon.glow_below is not None:
            edits.append(Glow(op="set_expiry_glow", target=target, below_seconds=icon.glow_below))
    if isinstance(icon, _MissingReminder) and icon.glow_when_missing is not None:
        edits.append(
            MissingGlow(op="set_missing_glow", target=target, enabled=icon.glow_when_missing)
        )
    if timer := icon.countdown:
        fields = timer.model_dump(exclude_none=True, exclude={"red_below"})
        warning = timer.red_below if isinstance(timer, Timer) else None
        # Clearing colour alone must not create or unhide a timer.
        if fields or warning is None:
            edits.append(Countdown(op="set_countdown", target=target, **fields))
        if warning is not None:
            edits.append(WarningColor(op="set_red_countdown", target=target, below_seconds=warning))
    if isinstance(icon, Cooldown | Edit) and icon.count_text:
        edits.append(CountText(op="set_count_text", target=target, **icon.count_text.model_dump()))
    if (
        isinstance(icon, _CooldownColour)
        and icon.grey_when is not None
        and (isinstance(icon, Edit) or icon.grey_when != "never")
    ):
        edits.append(SetCooldownGrey(op="set_cooldown_grey", target=target, when=icon.grey_when))
    return tuple(edits)


def _member(icon: Icon, group_name: str | None = None) -> AddAura:
    if isinstance(icon, Resource):
        return AddAura(
            op="add_aura",
            kind="resource",
            resource=icon.resource,
            display=icon.style(),
            display_name=icon.display_name,
            player_named=icon.player_named,
            group_name=group_name,
            settings=_settings(icon),
        )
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
        spells=icon.spells if isinstance(icon, Aura) else None,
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
    if isinstance(design, Create | Extend | Edit):
        sources = [design] if isinstance(design, Edit) else design.icons
        requested = {
            icon.spell for icon in sources if not isinstance(icon, Resource) and icon.spell
        }
        requested.update(
            key for icon in sources if isinstance(icon, _AuraSource) for key in icon.spells or ()
        )
        if requested - spells:
            raise AuraError("Choose a spell offered for this request or supply its exact ID.")
    if isinstance(design, Create | Extend):
        members = design.icons
        if isinstance(design, Create):
            first, *members = design.icons
            if isinstance(first, Resource):
                operations.append(
                    TrackResource(
                        op="track_resource",
                        resource=first.resource,
                        display=first.style(),
                        display_name=first.display_name,
                        player_named=first.player_named,
                    )
                )
            elif isinstance(first, Aura | DurationAura):
                operations.append(
                    TrackSpell(
                        op="track_spell",
                        display_name=first.display_name,
                        player_named=first.player_named,
                        spell=first.spell,
                        spells=first.spells if isinstance(first, Aura) else None,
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
        if (design.layout or (design.add and layout)) and any(
            edit.position for edit in design.edits
        ):
            raise DesignError(
                "Choose individual positions or a group layout. For centred rows use grid alignment=center without individual positions."
            )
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
        if design.resource:
            operations.append(
                SetResource(op="set_resource", target=target, resource=design.resource)
            )
        if design.spell or design.spells:
            operations.append(
                SetAuraSource(
                    op="set_aura_source",
                    target=target,
                    spell=design.spell,
                    spells=design.spells,
                    effect=design.named_effect,
                )
            )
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
        if design.show or design.grey_when not in (None, "never"):
            operations.append(
                CooldownShow(op="set_cooldown_show", target=target, show=design.show or "always")
            )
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
