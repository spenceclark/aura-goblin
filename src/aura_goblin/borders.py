"""Reviewed ForeverAuras icon borders. Each subborder is an independent layer."""

from collections.abc import Mapping
from typing import Literal, Self, cast

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from .serialization import AuraError, MutableTable, Table
from .text_style import Alpha, TextStyle
from .validation import UnsupportedBehaviour

GUIDANCE = (
    "FA subborder frames only. Hide existing frames with visible=false. "
    "An edge in the icon artwork requires cropping (native.zoom, fraction 0–1). "
    "Masque skins are external. cooldownEdge is the moving swipe edge. "
    "If the source is unclear, explain the options before changing artwork."
)


class Border(BaseModel):
    """Patch an icon frame. Omitted properties keep their values. No frame means no added outline."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    layer: int | Literal["all", "new"] | None = Field(
        default=None,
        description="1-based border number, all existing borders, or new to stack another. Omit to edit the only border or create the first.",
    )
    visible: bool | None = Field(
        default=None, description="border_visible. Hide without deleting the layer."
    )
    size: float | None = Field(
        default=None, ge=1, le=1024, description="border_size, thickness in px"
    )
    offset: float | None = Field(
        default=None,
        ge=-4096,
        le=4096,
        description="border_offset in px. Positive expands, negative insets.",
    )
    color: str | None = Field(default=None, description="border_color RGB, #RRGGBB")
    opacity: Alpha | None = Field(default=None, description="border_color opacity from 0 to 1")
    texture: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description="border_edge, exact installed SharedMedia border name",
    )
    pixel_perfect: bool | None = Field(
        default=None, description="border_ppscale, use physical pixels"
    )
    layer_alpha: Alpha | None = Field(
        default=None, description="border_alpha, separate frame multiplier"
    )

    @field_validator("color")
    @classmethod
    def rgb(cls, value: str | None) -> str | None:
        return TextStyle.valid_rgb(value)

    @field_validator("texture")
    @classmethod
    def media(cls, value: str | None) -> str | None:
        if value is not None and (
            not value.strip()
            or value != value.strip()
            or not all(c.isalnum() or c in " -_.'()+[]&" for c in value)
        ):
            raise ValueError("Use a SharedMedia border name without paths or markup.")
        return value

    @model_validator(mode="after")
    def valid_patch(self) -> Self:
        if isinstance(self.layer, int) and self.layer < 1:
            raise ValueError("Border numbers start at 1.")
        if not self.model_dump(exclude_none=True, exclude={"layer"}):
            raise ValueError("Choose at least one border setting.")
        return self


FIELDS = {
    "visible": "border_visible",
    "size": "border_size",
    "offset": "border_offset",
    "texture": "border_edge",
    "pixel_perfect": "border_ppscale",
    "layer_alpha": "border_alpha",
}
DEFAULT: Table = {
    "type": "subborder",
    "border_visible": True,
    "border_size": 2,
    "border_offset": 0,
    "border_edge": "Square Full White",
    "border_color": {1: 1, 2: 1, 3: 1, 4: 1},
    "border_alpha": 1,
}
ALLOWED = {*DEFAULT, "border_ppscale"}


def indexed(parts: Table) -> dict[int, Table]:
    result: dict[int, Table] = {}
    for i in range(1, len(parts) + 1):
        part = parts.get(i)
        if isinstance(part, Mapping) and part.get("type") == "subborder":
            result[i] = part
    return result


def without(parts: Table) -> MutableTable:
    frames = indexed(parts)
    if set(parts) != set(range(1, len(parts) + 1)):
        raise AuraError("Invalid icon layer indices.")
    return dict(enumerate((parts[i] for i in range(1, len(parts) + 1) if i not in frames), 1))


def reinsert(parts: Table, original: Table) -> MutableTable:
    """Rebuild cooldown text bindings while preserving the order of border layers."""
    ordered = [parts[i] for i in range(1, len(parts) + 1)]
    for i, part in indexed(original).items():
        ordered.insert(i - 1, part)
    return dict(enumerate(ordered, 1))


def read(part: Table) -> Border:
    """Accept known FA defaults and reject unknown settings, including detached layers."""
    if not part.keys() <= ALLOWED or part.get("type") != "subborder":
        raise AuraError("Unsupported border settings.")
    data = {**DEFAULT, "border_ppscale": False, **part}
    channels = data["border_color"]
    if (
        not isinstance(channels, Mapping)
        or set(channels) != {1, 2, 3, 4}
        or any(
            isinstance(v, bool) or not isinstance(v, int | float) or not 0 <= v <= 1
            for v in channels.values()
        )
    ):
        raise AuraError("Invalid border colour.")
    values = {name: data[key] for name, key in FIELDS.items()}
    rgba = cast(Mapping[int, float], channels)
    rgb = "".join(f"{round(rgba[i] * 255):02X}" for i in (1, 2, 3))
    try:
        return Border.model_validate({**values, "color": "#" + rgb, "opacity": channels[4]})
    except ValidationError as exc:
        raise AuraError("Unsupported icon border.") from exc


def styles(icon: Table) -> list[Border]:
    parts = icon.get("subRegions")
    if icon.get("regionType") != "icon" or not isinstance(parts, Mapping):
        return []
    return [read(part) for part in indexed(parts).values()]


def _number(value: float) -> int | float:
    """LibSerialize writes whole numbers as integers on re-export."""
    return int(value) if value.is_integer() else value


def patch(parts: Table, change: Border) -> MutableTable:
    result = dict(parts)
    layers = indexed(parts)
    target = change.layer
    if isinstance(target, int):
        if target > len(layers):
            raise UnsupportedBehaviour("That icon has no border with the requested number.")
        index = list(layers)[target - 1]
        layers = {index: layers[index]}
    elif target == "new" or (target is None and not layers):
        if change.model_dump(exclude_none=True) == {"visible": False}:
            return result
        layers = {len(parts) + 1: DEFAULT}
    elif target is None and len(layers) > 1:
        raise UnsupportedBehaviour(
            "This icon has multiple borders. Choose a border number or all borders."
        )
    for i, part in layers.items():
        updated = dict(part)
        for name, key in FIELDS.items():
            value = getattr(change, name)
            if value is not None:
                updated[key] = _number(value) if isinstance(value, float) else value
        if change.color is not None or change.opacity is not None:
            rgba = part.get("border_color", DEFAULT["border_color"])
            if not isinstance(rgba, Mapping):
                raise AuraError("Invalid border colour.")
            color = dict(rgba)
            if change.color:
                for channel in (1, 2, 3):
                    color[channel] = _number(
                        int(change.color[2 * channel - 1 : 2 * channel + 1], 16) / 255
                    )
            if change.opacity is not None:
                color[4] = _number(change.opacity)
            updated["border_color"] = color
        result[i] = updated
    return result


def describe(icon: Table, before: Table | None = None) -> list[str]:
    prior = styles(before) if before else []
    changes: list[str] = []
    for i, border in enumerate(styles(icon)):
        if i < len(prior) and prior[i] == border:
            continue
        state = "visible" if border.visible else "hidden"
        scale = "physical px" if border.pixel_perfect else "px"
        changes.append(
            f"Border {i + 1} {state}, {border.size:g} {scale}, {border.color}, "
            f"{border.opacity:.0%} opacity, {border.texture}, offset {border.offset:g} px, "
            f"layer alpha {border.layer_alpha:.0%}."
        )
    return changes
