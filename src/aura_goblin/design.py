"""Model-facing designs. Compile data into the same checked edits as the local editor."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from . import cooldowns
from .editing import (
    MAX_MEMBERS,
    AddAura,
    Arrange,
    Caster,
    CooldownShow,
    Countdown,
    Glow,
    MakeCopy,
    MemberEdit,
    Mode,
    Offset,
    Operation,
    Proposal,
    Reorder,
    Resize,
    Texts,
    TrackCooldown,
    TrackSpell,
    Visibility,
    WarningColor,
)
from .serialization import AuraError
from .validation import NodeId, SpellKey


class Spec(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")


class Size(Spec):
    width: int = Field(gt=0, le=1024)
    height: int = Field(gt=0, le=1024)


class Position(Spec):
    """Offset of the first icon from screen centre, or of a member from its parent."""

    x: int = Field(description="Horizontal pixels, zero on centre line, positive right")
    y: int = Field(description="Vertical pixels, zero on centre line, positive up")


class Timer(Spec):
    """Custom countdown text. Omit to preserve the current timer or client default."""

    visible: bool = True
    size: int | None = Field(default=None, ge=6, le=80)
    red_below: int | None = Field(
        default=None,
        ge=0,
        le=3600,
        description="Only countdown digits turn red below this many seconds. Off by default. Zero clears.",
    )


class Appearance(Spec):
    size: Size | None = None
    visibility: Mode | None = Field(
        default=None,
        description="active hides on expiry, always greys when absent, missing shows only absence",
    )
    glow_below: int | None = Field(
        default=None, ge=1, le=3600, description="Seconds remaining, strictly below"
    )
    countdown: Timer | None = None


class Aura(Appearance):
    """One icon tracks the spell's entire aura coverage, matching any included effect."""

    type: Literal["aura"]
    spell: SpellKey
    unit: Literal["player", "target"]
    caster: Literal["mine", "any"]


class Cooldown(Spec):
    type: Literal["cooldown"]
    spell: SpellKey
    show: cooldowns.Show
    size: Size | None = None


Icon = Annotated[Aura | Cooldown, Field(discriminator="type")]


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
    """Build one icon or a whole HUD in order from a blank or standalone draft."""

    type: Literal["create"]
    icons: list[Icon] = Field(min_length=1, max_length=MAX_MEMBERS - 1)
    position: Position | None = Field(
        default=None, description="Optional screen position override for the first icon or HUD."
    )
    layout: Layout | None = Field(default=None, description="Only for groups of two or more icons")


class Extend(Spec):
    """Append icons in the current layout. A supplied layout updates the whole group."""

    type: Literal["extend"]
    icons: list[Icon] = Field(min_length=1, max_length=5)
    layout: Layout | None = None


class Edit(Appearance):
    """Change only supplied settings on one existing display."""

    type: Literal["edit"]
    target: NodeId
    position: Position | None = None
    caster: Literal["mine", "any"] | None = None
    show: cooldowns.Show | None = None
    name: bool | None = Field(default=None, description="Spell name visibility")
    label: bool | None = Field(
        default=None, description="Other text visibility, excluding countdown"
    )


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
    Create | Extend | Edit | ArrangeGroup | MoveMember | Copy, Field(discriminator="type")
]


def _settings(icon: Icon | Edit, target: str = "root") -> tuple[MemberEdit, ...]:
    edits: list[MemberEdit] = []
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
            # Clearing colour alone must not create or unhide a timer.
            if (
                timer.red_below is None
                or timer.size is not None
                or "visible" in timer.model_fields_set
            ):
                edits.append(
                    Countdown(
                        op="set_countdown", target=target, visible=timer.visible, size=timer.size
                    )
                )
            if timer.red_below is not None:
                edits.append(
                    WarningColor(
                        op="set_red_countdown", target=target, below_seconds=timer.red_below
                    )
                )
    return tuple(edits)


def _member(icon: Icon) -> AddAura:
    if isinstance(icon, Cooldown):
        return AddAura(
            op="add_aura",
            spell=icon.spell,
            kind="cooldown",
            show=icon.show,
            settings=_settings(icon),
        )
    return AddAura(
        op="add_aura",
        spell=icon.spell,
        unit=icon.unit,
        caster=icon.caster,
        settings=_settings(icon),
    )


def compile_design(
    design: Design, revision: int, spells: set[str], layout: Arrange | None = None
) -> Proposal:
    operations: list[Operation] = []
    if isinstance(design, Create | Extend):
        if any(icon.spell not in spells for icon in design.icons):
            raise AuraError("Choose a spell offered for this request or supply its exact ID.")
        members = design.icons
        if isinstance(design, Create):
            first, *members = design.icons
            if isinstance(first, Aura):
                operations.append(
                    TrackSpell(
                        op="track_spell", spell=first.spell, unit=first.unit, caster=first.caster
                    )
                )
            else:
                operations.append(
                    TrackCooldown(op="track_cooldown", spell=first.spell, show=first.show)
                )
            operations.extend(_settings(first))
            if point := design.position:
                operations.append(Offset(op="set_screen_offset", x=point.x, y=point.y))
            if not members and design.layout:
                raise AuraError("A layout needs multiple icons.")
        operations.extend(_member(icon) for icon in members)
        if design.layout:
            operations.append(design.layout.arrange(layout if isinstance(design, Extend) else None))
        elif isinstance(design, Extend) and layout:
            operations.append(layout)
    elif isinstance(design, Edit):
        target = design.target
        operations.extend(_settings(design, target))
        if point := design.position:
            operations.append(Offset(op="set_screen_offset", target=target, x=point.x, y=point.y))
        if design.caster:
            operations.append(Caster(op="set_caster", target=target, caster=design.caster))
        if design.show:
            operations.append(CooldownShow(op="set_cooldown_show", target=target, show=design.show))
        if design.name is not None or design.label is not None:
            operations.append(
                Texts(op="set_texts", target=target, name=design.name, label=design.label)
            )
        if not operations:
            raise AuraError("Specify a setting to change.")
    elif isinstance(design, MoveMember):
        operations.append(Reorder(op="reorder", target=design.target, position=design.position))
    elif isinstance(design, ArrangeGroup):
        operations.append(design.layout.arrange(layout))
    else:
        operations.append(MakeCopy(op="make_copy"))
    return Proposal(base_revision=revision, operations=tuple(operations))
