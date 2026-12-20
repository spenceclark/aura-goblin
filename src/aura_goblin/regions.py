"""Native FA progress bars and standalone text on reviewed trigger layouts."""

from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from .serialization import AuraError, MutableTable, Table, Value

REGIONS = {"icon", "aurabar", "text"}
TOKENS = {"remaining": "%p", "name": "%n"}


def _hex_color(value: str) -> str:
    if (
        len(value) != 7
        or value[0] != "#"
        or any(char not in "0123456789abcdefABCDEF" for char in value[1:])
    ):
        raise ValueError("Use a six-digit colour such as #FF6600.")
    return value.upper()


class _Style(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    color: Annotated[str, AfterValidator(_hex_color)] | None = Field(
        default=None, description="Opaque #RRGGBB colour"
    )


class Bar(_Style):
    type: Literal["bar"]
    direction: (
        Literal["horizontal", "horizontal_inverse", "vertical", "vertical_inverse"] | None
    ) = None
    progress: Literal["remaining", "elapsed"] | None = None


class Text(_Style):
    type: Literal["text"]
    format: Literal["remaining", "name"] | None = None
    font_size: int | None = Field(default=None, ge=6, le=80)


Display = Annotated[Bar | Text, Field(discriminator="type")]


def _color(value: str) -> Table:
    # Emit whole channels as integers, matching Lua's re-export.
    channels = [int(value[i : i + 2], 16) for i in (1, 3, 5)]
    return dict(enumerate([n // 255 if n in (0, 255) else n / 255 for n in channels] + [1], 1))


def _read_color(value: Value | None) -> str:
    if not isinstance(value, Mapping) or value.get(4) != 1:
        raise AuraError("Expected an opaque display colour.")
    color = "#"
    for index in (1, 2, 3):
        channel = value.get(index)
        if (
            isinstance(channel, bool)
            or not isinstance(channel, int | float)
            or not 0 <= channel <= 1
        ):
            raise AuraError("Unsupported colour channel.")
        color += f"{round(channel * 255):02X}"
    return color


def display_of(row: Table) -> Display | None:
    """Project only typed settings. Full template validation checks the remaining data."""
    if row.get("regionType") == "icon":
        return None
    try:
        if row.get("regionType") == "aurabar":
            direction = row.get("orientation")
            if isinstance(direction, str) and isinstance(row.get("inverse"), bool):
                return Bar.model_validate(
                    dict(
                        type="bar",
                        direction=direction.lower(),
                        progress="elapsed" if row.get("inverse") else "remaining",
                        color=_read_color(row.get("barColor")),
                    )
                )
        if row.get("regionType") == "text":
            for name, token in TOKENS.items():
                if row.get("displayText") == token:
                    return Text.model_validate(
                        dict(
                            type="text",
                            format=name,
                            font_size=row.get("fontSize"),
                            color=_read_color(row.get("color")),
                        )
                    )
    except ValidationError:
        pass
    raise AuraError("Unsupported bar or standalone text settings.")


def describe_display(display: Display) -> str:
    if isinstance(display, Bar):
        direction = display.direction or "horizontal"
        if direction.endswith("_inverse"):
            direction = "reversed " + direction.removesuffix("_inverse")
        progress = display.progress or "remaining"
        return f" A {direction} progress bar shows {progress} time in {display.color or '#FF0000'}."
    content = "the name" if display.format == "name" else "remaining time"
    return f" Standalone text shows {content} in {display.color or '#FFFFFF'} at {display.font_size or 18} px."


def build(source: Table, display: Display, *, keep_size: bool = False) -> MutableTable:
    """Compile from a generated icon recipe, never an arbitrary imported display."""
    row: MutableTable = {
        key: source[key]
        for key in (
            "id",
            "uid",
            "internalVersion",
            "tocversion",
            "anchorFrameType",
            "anchorPoint",
            "selfPoint",
            "xOffset",
            "yOffset",
            "load",
            "triggers",
            "actions",
            "animation",
            "information",
            "blizzardAuraDisplay",
        )
        if key in source
    }
    row["conditions"] = {}
    if isinstance(display, Bar):
        orientation = (display.direction or "horizontal").upper()
        width, height = (15, 200) if orientation.startswith("VERTICAL") else (200, 15)
        row.update(
            regionType="aurabar",
            orientation=orientation,
            textureSource="LSM",
            texture="Blizzard",
            icon=False,
            inverse=display.progress == "elapsed",
            barColor=_color(display.color or "#FF0000"),
            backgroundColor={1: 0, 2: 0, 3: 0, 4: 0.5},
            progressSource={1: -1, 2: ""},
            subRegions={1: {"type": "subbackground"}, 2: {"type": "subforeground"}},
        )
    else:
        width, height = 200, 30
        row.update(
            regionType="text",
            color=_color(display.color or "#FFFFFF"),
            displayText=TOKENS[display.format or "remaining"],
            fontSize=display.font_size or 18,
            font="Friz Quadrata TT",
            outline="OUTLINE",
            justify="CENTER",
            automaticWidth="Fixed",
            wordWrap="WordWrap",
            subRegions={1: {"type": "subbackground"}},
        )
    row["width"] = source["width"] if keep_size else width
    row["height"] = source["height"] if keep_size else height
    if isinstance(display, Text):
        row["fixedWidth"] = row["width"]
    return row


def patch(row: Table, display: Display) -> MutableTable:
    """An edit addresses fields of the existing region only, without resetting omissions."""
    current = display_of(row)
    if current is None or current.type != display.type:
        raise AuraError("Select an existing display of the same type to change its appearance.")
    changes: MutableTable = {}
    if isinstance(display, Bar):
        if display.direction:
            changes["orientation"] = display.direction.upper()
        if display.progress:
            changes["inverse"] = display.progress == "elapsed"
        if display.color:
            changes["barColor"] = _color(display.color)
    else:
        if display.format:
            changes["displayText"] = TOKENS[display.format]
        if display.font_size:
            changes["fontSize"] = display.font_size
        if display.color:
            changes["color"] = _color(display.color)
    if not changes:
        raise AuraError("Specify at least one display setting to change.")
    return changes
