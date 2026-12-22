"""Static icon appearance and the native Modern aura glow renderer."""

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from . import text_style
from .serialization import AuraError, MutableTable, Table
from .validation import UnsupportedBehaviour

WHITE: Table = {1: 1, 2: 1, 3: 1, 4: 1}


class _Patch(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)

    @field_validator("color", check_fields=False)
    @classmethod
    def rgb(cls, value: str | None) -> str | None:
        if value == "default" and cls is GlowStyle:
            return value
        return text_style.TextStyle.valid_rgb(value)

    @model_validator(mode="after")
    def nonempty(self) -> Self:
        if not self.model_dump(exclude_none=True, exclude={"target"}):
            raise ValueError("Choose at least one appearance setting.")
        return self


class IconStyle(_Patch):
    """Static icon appearance. Changes apply in every state, independently of greying and glow."""

    color: str | None = Field(
        default=None, description="Artwork tint #RRGGBB. White restores original colours."
    )
    alpha: text_style.Alpha | None = Field(
        default=None, description="Whole display opacity, 0 invisible to 1 opaque, including text."
    )
    keepAspectRatio: bool | None = Field(
        default=None, description="Preserve texture proportions on rectangular icons."
    )
    inverse: bool | None = Field(
        default=None,
        description="FA Inverse changes swipe direction only. Defaults on for cooldowns, off for auras. Independent of grey_when.",
    )
    displayIcon: Annotated[int, Field(ge=1, le=2147483647)] | Literal["auto"] | None = Field(
        default=None,
        description="Override artwork with a supplied texture FileDataID, or auto for trigger artwork. Keep tracking unchanged.",
    )


class GlowStyle(_Patch):
    """Style an enabled glow. Set glow_below or glow_when_missing separately to enable one."""

    target: Literal["expiry", "missing", "both"] | None = Field(
        default=None, description="Omit for the only glow. Specify which when both are enabled."
    )
    glowType: Literal["buttonOverlay", "Pixel", "ACShine", "Proc"] | None = None
    color: str | None = Field(
        default=None,
        description="glowColor #RRGGBB enables custom colour. default restores FA colour.",
    )
    glowFrequency: float | None = Field(
        default=None,
        ge=-10,
        le=10,
        description="Speed except Proc. Negative reverses Pixel and ACShine.",
    )
    glowDuration: float | None = Field(
        default=None, ge=0.1, le=10, description="Proc loop seconds only."
    )
    glowLines: int | None = Field(
        default=None, ge=1, le=32, description="Pixel lines or ACShine particles."
    )
    glowThickness: float | None = Field(default=None, ge=0.5, le=12, description="Pixel only, px.")
    glowLength: float | None = Field(
        default=None, ge=0, le=1024, description="Pixel only, px. Zero for automatic length."
    )
    glowBorder: bool | None = Field(default=None, description="Pixel only, dark backing.")
    glowScale: float | None = Field(
        default=None, ge=0.25, le=4, description="Proc or ACShine size multiplier."
    )
    glowXOffset: float | None = Field(
        default=None,
        ge=-200,
        le=200,
        description="Expand horizontally in px per side. Negative insets.",
    )
    glowYOffset: float | None = Field(
        default=None,
        ge=-200,
        le=200,
        description="Expand vertically in px per side. Negative insets.",
    )


TYPES = {
    "glowFrequency": ("buttonOverlay", "Pixel", "ACShine"),
    "glowDuration": ("Proc",),
    "glowLines": ("Pixel", "ACShine"),
    "glowThickness": ("Pixel",),
    "glowLength": ("Pixel",),
    "glowBorder": ("Pixel",),
    "glowScale": ("ACShine", "Proc"),
}
ROOT_KEYS = (*IconStyle.model_fields, "iconSource")
GLOW_KEYS = (set(GlowStyle.model_fields) - {"color", "target"}) | {
    "glowColor",
    "useGlowColor",
    "type",
    "glow",
}


def _number(value: float) -> int | float:
    return int(value) if isinstance(value, float) and value.is_integer() else value


def _rgb(hex_color: str, prior: Table) -> Table:
    return {
        **{i: _number(int(hex_color[2 * i - 1 : 2 * i + 1], 16) / 255) for i in range(1, 4)},
        4: prior[4],
    }


def read(icon: Table) -> IconStyle | None:
    if icon["regionType"] != "icon":
        return None
    source = icon.get("iconSource")
    if type(source) is not int or source not in (-1, 0) or (source == -1 and "displayIcon" in icon):
        raise AuraError("Unsupported icon artwork source.")
    if source == 0 and type(icon.get("displayIcon")) is not int:
        raise AuraError("A fixed icon needs a texture FileDataID.")
    try:
        return IconStyle.model_validate(
            dict(
                color=text_style.hex_rgb(text_style.channels(icon.get("color", WHITE))),
                alpha=icon.get("alpha", 1),
                keepAspectRatio=icon.get("keepAspectRatio", False),
                inverse=icon.get("inverse", False),
                displayIcon=icon.get("displayIcon") if source == 0 else "auto",
            )
        )
    except ValidationError as exc:
        raise AuraError("Invalid icon appearance.") from exc


def patch(icon: MutableTable, style: IconStyle) -> None:
    before = read(icon)
    if not before:
        raise UnsupportedBehaviour("Icon appearance requires an icon.")
    for key, value in style.model_dump(exclude_none=True).items():
        if getattr(before, key) == value:
            continue
        if key == "color":
            icon[key] = _rgb(value, text_style.channels(icon.get(key, WHITE)))
        elif key == "displayIcon":
            icon["iconSource"] = -1 if value == "auto" else 0
            if value == "auto":
                icon.pop(key, None)
            else:
                icon[key] = value
        else:
            icon[key] = _number(value)


def read_glow(layer: Table) -> GlowStyle:
    if (
        not layer.keys() <= GLOW_KEYS
        or layer.get("type") != "subglow"
        or layer.get("glow") is not False
        or type(layer.get("useGlowColor", False)) is not bool
        or "glowType" not in layer
    ):
        raise AuraError("Unsupported aura glow settings.")
    color = text_style.hex_rgb(text_style.channels(layer.get("glowColor", WHITE)))
    try:
        return GlowStyle.model_validate(
            {
                **{k: v for k, v in layer.items() if k in GlowStyle.model_fields},
                "color": color if layer.get("useGlowColor") else "default",
            }
        )
    except ValidationError as exc:
        raise AuraError("Invalid aura glow settings.") from exc


def patch_glow(layer: Table, style: GlowStyle) -> Table:
    result = dict(layer)
    kind = style.glowType or read_glow(layer).glowType
    for key, value in style.model_dump(exclude_none=True, exclude={"target"}).items():
        if key in TYPES and kind not in TYPES[key]:
            raise UnsupportedBehaviour(
                "That setting does not apply to this glow type. Pixel supports thickness, length and border. Proc uses duration instead of frequency. Scale applies to Proc or ACShine, and lines apply to Pixel or ACShine."
            )
        if key == "color":
            result["useGlowColor"] = value != "default"
            if value != "default":
                result["glowColor"] = _rgb(
                    value, text_style.channels(layer.get("glowColor", WHITE))
                )
        else:
            result[key] = _number(value)
    return result


def defaults(cooldown: bool) -> IconStyle:
    return IconStyle(
        color="#FFFFFF", alpha=1, keepAspectRatio=False, inverse=cooldown, displayIcon="auto"
    )


def describe(icon: Table, before: Table | None, cooldown: bool) -> list[str]:
    style = read(icon)
    prior = (read(before) if before else None) or defaults(cooldown)
    changes: list[str] = []
    if not style:
        return changes
    if style.alpha is not None and style.alpha != prior.alpha:
        changes.append(f"Whole icon opacity {style.alpha * 100:g}%.")
    if style.color != prior.color:
        changes.append(f"Artwork tint {style.color}.")
    if style.displayIcon != prior.displayIcon:
        changes.append(
            "Use the tracked artwork."
            if style.displayIcon == "auto"
            else f"Artwork FileDataID {style.displayIcon}. Check the texture in game."
        )
    if style.keepAspectRatio != prior.keepAspectRatio:
        changes.append(
            "Preserve artwork proportions." if style.keepAspectRatio else "Stretch artwork to fit."
        )
    if style.inverse != prior.inverse:
        changes.append("Swipe Inverse on." if style.inverse else "Swipe Inverse off.")
    return changes


def describe_glow(name: str, style: GlowStyle, old: GlowStyle | None) -> str:
    prior = old or GlowStyle(glowType="buttonOverlay", color="default")
    changed = [
        f"{key} {value}"
        for key, value in style.model_dump(exclude_none=True).items()
        if getattr(prior, key) != value
    ]
    if not changed:
        return ""
    return f"{name.capitalize()} glow " + ", ".join(changed) + "."
