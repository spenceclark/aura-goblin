"""Typed styling of FA timer and inventory subtexts. Their tokens belong to the triggers."""

from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator

from .serialization import AuraError, MutableTable, Table, Value

type Point = Literal[
    "TOPLEFT", "TOP", "TOPRIGHT", "LEFT", "CENTER", "RIGHT", "BOTTOMLEFT", "BOTTOM", "BOTTOMRIGHT"
]
type Offset = Annotated[int, Field(ge=-4096, le=4096)]
type Alpha = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False)]


class TextStyle(BaseModel):
    """Partial icon text settings. Colours are #RRGGBB, opacity is 0–1, offsets are pixels."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)

    visible: bool | None = None
    size: int | None = Field(default=None, ge=6, le=80)
    font: str | None = Field(
        default=None,
        min_length=1,
        max_length=80,
        description="Use the exact SharedMedia name supplied, including spelling and case. Font availability is checked in game.",
    )
    color: str | None = None
    opacity: Alpha | None = None
    outline: (
        Literal[
            "NONE",
            "OUTLINE",
            "THICKOUTLINE",
            "MONOCHROME",
            "MONOCHROME|OUTLINE",
            "MONOCHROME|THICKOUTLINE",
            "OUTLINE|SLUG",
            "THICKOUTLINE|SLUG",
        ]
        | None
    ) = None
    shadow_color: str | None = None
    shadow_opacity: Alpha | None = None
    shadow_x: Offset | None = None
    shadow_y: Offset | None = None
    anchor: Point | None = None
    x: Offset | None = None
    y: Offset | None = None
    align: Literal["LEFT", "CENTER", "RIGHT"] | None = None
    rotation: Literal["NONE", "LEFT", "RIGHT"] | None = None

    @field_validator("color", "shadow_color")
    @classmethod
    def valid_rgb(cls, value: str | None) -> str | None:
        if value is None:
            return None
        if (
            len(value) != 7
            or value[0] != "#"
            or any(c not in "0123456789abcdefABCDEF" for c in value[1:])
        ):
            raise ValueError("Use a six-digit RGB colour such as #FFD700.")
        return value.upper()

    @field_validator("font")
    @classmethod
    def font_name(cls, value: str | None) -> str | None:
        if value is not None and (
            not value.strip()
            or value != value.strip()
            or not all(c.isalnum() or c in " -_.'()+[]&" for c in value)
        ):
            raise ValueError("Choose a SharedMedia font name without paths or markup.")
        return value


FIELDS = {
    "visible": "text_visible",
    "size": "text_fontSize",
    "font": "text_font",
    "outline": "text_fontType",
    "anchor": "anchor_point",
    "x": "text_anchorXOffset",
    "y": "text_anchorYOffset",
    "align": "text_justify",
    "rotation": "rotateText",
    "shadow_x": "text_shadowXOffset",
    "shadow_y": "text_shadowYOffset",
}
COLORS = (
    ("text_color", "color", "opacity"),
    ("text_shadowColor", "shadow_color", "shadow_opacity"),
)
OPTIONAL: Table = {
    "rotateText": "NONE",
    "text_shadowXOffset": 0,
    "text_shadowYOffset": 0,
    "text_shadowColor": {1: 0, 2: 0, 3: 0, 4: 1},
}


def _channels(value: Value | None) -> Table:
    if (
        not isinstance(value, Mapping)
        or set(value) != {1, 2, 3, 4}
        or not all(
            isinstance(c, int | float) and not isinstance(c, bool) and 0 <= c <= 1
            for c in value.values()
        )
    ):
        raise AuraError("Invalid icon text colour.")
    return value


def _rgb(color: Table) -> str:
    parts: list[str] = []
    for i in (1, 2, 3):
        channel = color[i]
        assert isinstance(channel, int | float)
        parts.append(f"{round(channel * 255):02X}")
    return "#" + "".join(parts)


def read(part: Table) -> TextStyle:
    """Validate all supported native fields before recognising or editing a text layer."""
    values = {field: part.get(key, OPTIONAL.get(key)) for field, key in FIELDS.items()}
    if None in values.values() or part.get("text_selfPoint") != values["anchor"]:
        raise AuraError("Unsupported text layout.")
    if values["outline"] == "None":
        values["outline"] = "NONE"
    for key, rgb, alpha in COLORS:
        color = _channels(part.get(key, OPTIONAL.get(key)))
        values[rgb] = _rgb(color)
        values[alpha] = color[4]
    try:
        return TextStyle.model_validate(values)
    except ValidationError as exc:
        raise AuraError("Unsupported icon text style.") from exc


def template(base: Table, actual: Table) -> MutableTable:
    """Allow only validated style variation. Token, formatter and other keys still match exactly."""
    read(actual)
    result = dict(base)
    for key in (*FIELDS.values(), "text_selfPoint", "text_color", "text_shadowColor"):
        if key in actual:
            result[key] = actual[key]
    return result


def patch(part: Table, style: TextStyle) -> MutableTable:
    result = dict(part)
    changes = style.model_dump(exclude_none=True, include=set(TextStyle.model_fields))
    for field, key in FIELDS.items():
        if field in changes:
            value = changes[field]
            result[key] = "None" if field == "outline" and value == "NONE" else value
    if style.anchor:
        result["text_selfPoint"] = style.anchor
    for key, rgb, alpha in COLORS:
        if rgb not in changes and alpha not in changes:
            continue
        color = dict(_channels(part.get(key, OPTIONAL.get(key))))
        if rgb in changes:
            for i in (1, 2, 3):
                channel = int(changes[rgb][2 * i - 1 : 2 * i + 1], 16)
                color[i] = channel // 255 if channel in (0, 255) else channel / 255
        if alpha in changes:
            opacity = changes[alpha]
            color[4] = int(opacity) if opacity in (0, 1) else opacity
        result[key] = color
    return result


def differences(style: TextStyle, base: TextStyle) -> dict[str, object]:
    before = base.model_dump()
    return {k: v for k, v in style.model_dump().items() if v != before[k]}


def describe(label: str, changes: dict[str, object]) -> str:
    settings: list[str] = []
    for field, value in changes.items():
        if field == "visible":
            settings.append("shown" if value else "hidden")
        elif field == "size":
            settings.append(f"{value} px")
        else:
            name = field.replace("_", " ").replace("color", "colour")
            settings.append(f"{name} {value}")
    return f"{label} text ({', '.join(settings)})." if settings else ""
