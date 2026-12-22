"""Typed FA bar and standalone text properties shared by creation, editing and discovery."""

from collections.abc import Mapping
from typing import Annotated, Any, Literal, cast

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError

from . import cooldowns, layouts, resources, text_style
from .serialization import AuraError, MutableTable, Table
from .validation import UnsupportedBehaviour

REGIONS = {"icon", "aurabar", "text"}
TOKENS = {"remaining": "%p", "name": "%n"}
type RGB = Annotated[str, AfterValidator(text_style.TextStyle.valid_rgb)]
type Media = Annotated[
    str, Field(min_length=1, max_length=80), AfterValidator(text_style.TextStyle.font_name)
]
type Pixel = Annotated[int, Field(ge=1, le=1024)]


class _Style(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True, allow_inf_nan=False)
    color: RGB | None = Field(default=None, description="Fill or text colour #RRGGBB")
    opacity: text_style.Alpha | None = Field(default=None, description="Fill or text opacity 0–1")
    alpha: text_style.Alpha | None = Field(default=None, description="Whole display opacity 0–1")


class ResourceBar(_Style):
    """Static bar filled to the unit's current value. Configure digits in resource.value_text."""

    type: Literal["bar"]
    direction: (
        Literal["horizontal", "horizontal_inverse", "vertical", "vertical_inverse"] | None
    ) = None
    texture: Media | None = Field(
        default=None, description="Exact installed SharedMedia status bar name."
    )
    background_color: RGB | None = None
    background_opacity: text_style.Alpha | None = None
    gradient: bool | None = Field(
        default=None, description="enableGradient, cooldown and resource bars only."
    )
    gradient_color: RGB | None = Field(
        default=None, description="barColor2, the second gradient colour."
    )
    gradient_orientation: Literal["HORIZONTAL", "VERTICAL"] | None = None
    spark: bool | None = Field(
        default=None,
        description="Moving highlight at the fill edge, cooldown and resource bars only.",
    )
    spark_width: Pixel | None = None
    spark_height: Pixel | None = None
    spark_color: RGB | None = None
    spark_x: text_style.Offset | None = None
    spark_y: text_style.Offset | None = None
    spark_hidden: Literal["NEVER", "EMPTY", "FULL", "BOTH"] | None = None


class Bar(ResourceBar):
    """Timer bar. Remaining progress counts down by default. Use time_text for digits. Gradient and spark require a cooldown."""

    progress: Literal["remaining", "elapsed"] | None = None
    icon: bool | None = Field(
        default=None, description="Attach the tracked icon inside the bar bounds."
    )
    icon_side: Literal["left", "right", "top", "bottom"] | None = Field(
        default=None, description="Physical side. Horizontal left/right, vertical top/bottom."
    )
    icon_color: RGB | None = None
    icon_zoom: float | None = Field(
        default=None, ge=0, le=0.9, description="Native zoom on the attached icon."
    )
    name_text: text_style.TextStyle | None = Field(
        default=None, description="Source name label. Defaults to left. Omit rotation."
    )
    time_text: text_style.TextStyle | None = Field(
        default=None, description="Remaining time label. Defaults to right. Omit rotation."
    )


class ResourceText(_Style):
    """Standalone number. Configure its binding in resource.value."""

    type: Literal["text"]
    font_size: int | None = Field(default=None, ge=6, le=80)
    font: Media | None = Field(default=None, description="Exact installed SharedMedia font name.")
    outline: text_style.Outline | None = None
    align: Literal["LEFT", "CENTER", "RIGHT"] | None = None
    wrap: Literal["WordWrap", "Elide"] | None = None
    shadow_color: RGB | None = None
    shadow_opacity: text_style.Alpha | None = None
    shadow_x: text_style.Offset | None = None
    shadow_y: text_style.Offset | None = None


class Text(ResourceText):
    format: Literal["remaining", "name"] | None = None
    time_format: Literal["compact", "seconds", "client"] | None = Field(
        default=None, description="Remaining aura time only. Omit to preserve."
    )


Display = Annotated[Bar | Text, Field(discriminator="type")]

# Field -> (native name, effective builder default). Colours keep their alpha on RGB changes.
BAR = {
    "alpha": ("alpha", 1),
    "texture": ("texture", "Blizzard"),
    "icon": ("icon", False),
    "icon_zoom": ("zoom", 0),
    "gradient": ("enableGradient", False),
    "gradient_orientation": ("gradientOrientation", "HORIZONTAL"),
    "spark": ("spark", False),
    "spark_width": ("sparkWidth", 10),
    "spark_height": ("sparkHeight", 30),
    "spark_x": ("sparkOffsetX", 0),
    "spark_y": ("sparkOffsetY", 0),
    "spark_hidden": ("sparkHidden", "NEVER"),
}
TEXT = {
    "alpha": ("alpha", 1),
    "font": ("font", "Friz Quadrata TT"),
    "outline": ("outline", "OUTLINE"),
    "align": ("justify", "CENTER"),
    "wrap": ("wordWrap", "WordWrap"),
    "shadow_x": ("shadowXOffset", 1),
    "shadow_y": ("shadowYOffset", -1),
}
BAR_COLORS = {
    "barColor": ("color", "opacity", "#FF0000", 1),
    "backgroundColor": ("background_color", "background_opacity", "#000000", 0.5),
    "icon_color": ("icon_color", None, "#FFFFFF", 1),
    "barColor2": ("gradient_color", None, "#FFFF00", 1),
    "sparkColor": ("spark_color", None, "#FFFFFF", 1),
}
TEXT_COLORS = {
    "color": ("color", "opacity", "#FFFFFF", 1),
    "shadowColor": ("shadow_color", "shadow_opacity", "#000000", 1),
}
LABELS = {"name_text": "%n", "time_text": "%p"}
TIME_KEY = "displayText_format_p_time_format"
FORMATS = {"client": 0, **layouts.AURA_TIME_FORMATS}
COOLDOWN_ONLY = {key for key in Bar.model_fields if key.startswith(("gradient", "spark"))}
# SecretAuraSingle.lua Followable excludes another Modern aura even when the
# primary filter has no match. Independent timers can overlap or end in either order.
AURA_TIMER_LIMIT = (
    "Each aura bar or text tracks one active source. It cannot switch to a different aura "
    "on expiry or start a second timer. Separate bars can overlap in time and need agreement."
)
AURA_BAR_LIMIT = (
    "Modern aura bars do not render gradients or sparks. These effects require a cooldown bar."
)


def _table(value: object) -> Table:
    if not isinstance(value, Mapping):
        raise AuraError("Invalid bar or text layer.")
    return cast(Table, value)


def _number(value: float) -> int | float:
    return int(value) if isinstance(value, float) and value.is_integer() else value


def rgba(value: str, opacity: float = 1) -> MutableTable:
    return {
        **{i: _number(int(value[2 * i - 1 : 2 * i + 1], 16) / 255) for i in range(1, 4)},
        4: _number(opacity),
    }


def _sides(vertical: bool, cooldown: bool) -> tuple[str, str]:
    # SecretAuraAppearance.SetPoint and AuraBar's vertical anchors use opposite ends.
    if vertical:
        return ("top", "bottom") if cooldown else ("bottom", "top")
    return ("left", "right")


def _base_label(name: str, cooldown: bool) -> MutableTable:
    if name == "name_text":
        layer = layouts.subtext("%n", 12, 0, rgba("#FFFFFF"))
        point = "LEFT"
    else:
        layer = layouts.countdown_text(aura_format=None if cooldown else "compact")
        layer["text_fontSize"] = 12
        point = "RIGHT"
    layer.update(
        anchor_point=point, text_selfPoint=point, text_anchorXOffset=2 if point == "LEFT" else -2
    )
    return layer


def _labels(row: Table) -> dict[str, int]:
    parts = _table(row.get("subRegions"))
    found: dict[str, int] = {}
    for i in range(3, len(parts) + 1):
        part = _table(parts.get(i))
        name = next((k for k, v in LABELS.items() if part.get("text_text") == v), None)
        if (
            not name
            or name in found
            or part.get("type") != "subtext"
            or part.get("rotateText", "NONE") != "NONE"
        ):
            raise AuraError("Expected one name and one remaining-time layer at most.")
        found[name] = i
    return found


def _read(row: Table, bar: bool) -> dict[str, Any]:
    data: dict[str, Any] = {}
    props = BAR if bar else TEXT
    colors = BAR_COLORS if bar else TEXT_COLORS
    for name, (key, _) in props.items():
        if key in row:
            value = row[key]
            data[name] = "NONE" if name == "outline" and value == "None" else value
    for key, (rgb, opacity, _, _) in colors.items():
        if key in row:
            color = text_style.channels(row[key])
            data[rgb] = text_style.hex_rgb(color)
            if opacity:
                data[opacity] = color[4]
            elif color[4] != 1:
                raise AuraError("Unsupported secondary colour opacity.")
    return data


def display_of(row: Table) -> Display | None:
    """Read only typed properties. The template subsequently checks every other key."""
    if row.get("regionType") == "icon":
        return None
    bar = row.get("regionType") == "aurabar"
    data = _read(row, bar)
    resource = resources.is_resource(row)
    cooldown = cooldowns.is_cooldown(row) or resource
    try:
        if bar:
            direction = row.get("orientation")
            if (
                not isinstance(direction, str)
                or not isinstance(row.get("inverse"), bool)
                or type(row.get("icon")) is not bool
            ):
                raise AuraError("Invalid bar settings.")
            side = row.get("icon_side", "RIGHT")
            if side not in ("LEFT", "RIGHT"):
                raise AuraError("Invalid attached icon position.")
            if row["icon"] or side == "LEFT":
                data["icon_side"] = _sides(direction.startswith("VERTICAL"), cooldown)[
                    side == "RIGHT"
                ]
            for name, i in ({} if resource else _labels(row)).items():
                data[name] = text_style.read(_table(_table(row["subRegions"])[i]))
            model = Bar.model_validate(
                dict(
                    type="bar",
                    direction=direction.lower(),
                    progress=None if resource else "elapsed" if row["inverse"] else "remaining",
                    **data,
                )
            )
        elif row.get("regionType") == "text":
            content = next((k for k, v in TOKENS.items() if v == row.get("displayText")), None)
            if (not resource and not content) or type(row.get("fontSize")) is not int:
                raise AuraError("Unsupported standalone text binding.")
            if TIME_KEY in row:
                fmt = row[TIME_KEY]
                if type(fmt) is not int or fmt not in FORMATS.values() or (cooldown and fmt != 0):
                    raise AuraError("Unsupported standalone time format.")
                if fmt:
                    data["time_format"] = next(k for k, v in FORMATS.items() if v == fmt)
            model = Text.model_validate(
                dict(
                    type="text",
                    format=None if resource else content,
                    font_size=row["fontSize"],
                    **data,
                )
            )
        else:
            raise AuraError("Unsupported display type.")
    except ValidationError as exc:
        raise AuraError("Unsupported bar or standalone text settings.") from exc
    # Compare default-filled game exports with sparse editor drafts.
    defaults = style_defaults(bar)
    sparse = {
        k: v
        for k, v in model.model_dump(exclude_none=True).items()
        if k not in defaults or v != defaults[k]
    }
    if bar and not cooldown and COOLDOWN_ONLY.intersection(sparse):
        raise UnsupportedBehaviour(AURA_BAR_LIMIT)
    return type(model).model_validate(sparse)


def style_defaults(bar: bool) -> dict[str, Any]:
    defaults: dict[str, Any] = {k: v for k, (_, v) in (BAR if bar else TEXT).items()}
    for rgb, opacity, default, amount in (BAR_COLORS if bar else TEXT_COLORS).values():
        if rgb != "color":
            defaults[rgb] = default
        if opacity:
            defaults[opacity] = amount
    return defaults


def controls(kind: str) -> dict[str, dict[str, Any]]:
    """Build editor controls from the validated patch types and native field mapping."""
    bar = kind == "bar"
    schema = (Bar if bar else Text).model_json_schema()
    native = {k: v[0] for k, v in (BAR if bar else TEXT).items()}
    for k, (rgb, opacity, _, _) in (BAR_COLORS if bar else TEXT_COLORS).items():
        native[rgb] = k
        if opacity:
            native[opacity] = k
    defaults = style_defaults(bar)
    if bar:
        defaults["icon_side"] = "right"
        native["icon_side"] = "icon_side"
    else:
        defaults["time_format"] = "client"
        native["time_format"] = TIME_KEY
    result: dict[str, dict[str, Any]] = {}
    for key, default in defaults.items():
        spec = schema["properties"][key]["anyOf"][0]
        if "$ref" in spec:
            spec = schema["$defs"][spec["$ref"].split("/")[-1]]
        control = {
            k: v
            for k, v in spec.items()
            if k in ("type", "enum", "minimum", "maximum", "maxLength")
        }
        control.update(default=default, native=native[key])
        if key in COOLDOWN_ONLY:
            control["source"] = "cooldown"
        if key == "time_format":
            control["source"] = "aura"
        result[key] = control
    if bar:
        layer_schema = text_style.TextStyle.model_json_schema()
        fields: dict[str, Any] = {}
        for field, info in layer_schema["properties"].items():
            if field == "rotation":
                continue
            rule = info["anyOf"][0]
            if "$ref" in rule:
                rule = layer_schema["$defs"][rule["$ref"].split("/")[-1]]
            fields[field] = rule
        for name in LABELS:
            result[name] = dict(
                fields=fields,
                type="layer",
                native="subtext",
                default=text_style.read(_base_label(name, False)).model_dump(exclude={"rotation"}),
            )
    return result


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
            barColor=rgba(display.color or "#FF0000"),
            backgroundColor={1: 0, 2: 0, 3: 0, 4: 0.5},
            progressSource={1: -1, 2: ""},
            subRegions={1: {"type": "subbackground"}, 2: {"type": "subforeground"}},
        )
    else:
        width, height = 200, 30
        row.update(
            regionType="text",
            color=rgba(display.color or "#FFFFFF"),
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
    row.update(_changes(row, display))
    return row


def _changes(row: Table, display: Display) -> MutableTable:
    patch: MutableTable = {}
    bar = isinstance(display, Bar)
    resource = resources.is_resource(row)
    cooldown = cooldowns.is_cooldown(row) or resource
    values = display.model_dump(exclude_none=True, exclude={"type"})
    if resource and (
        {"progress", "format", "time_format", "name_text", "time_text"}.intersection(values)
        or any(k.startswith("icon") and values[k] is not False for k in values)
    ):
        raise UnsupportedBehaviour(
            "Resources use static progress and a numeric value. Choose resource.value and resource.value_text instead of timer fields or an attached icon."
        )
    for name, (key, _) in (BAR if bar else TEXT).items():
        if name in values:
            value = values[name]
            patch[key] = "None" if name == "outline" and value == "NONE" else _number(value)
    for key, (rgb, opacity, default, amount) in (BAR_COLORS if bar else TEXT_COLORS).items():
        if rgb in values or (opacity and opacity in values):
            prior = text_style.channels(row.get(key, rgba(default, amount)))
            color = dict(prior)
            if rgb in values and text_style.hex_rgb(prior) != values[rgb]:
                color.update(rgba(values[rgb]))
                color[4] = prior[4]
            if opacity and opacity in values:
                color[4] = _number(values[opacity])
            patch[key] = color
    if isinstance(display, Bar):
        if not cooldown and COOLDOWN_ONLY.intersection(values):
            raise UnsupportedBehaviour(AURA_BAR_LIMIT)
        if display.direction:
            patch["orientation"] = display.direction.upper()
        if display.progress:
            patch["inverse"] = display.progress == "elapsed"
        for flag in ("icon", "spark", "gradient"):
            native = BAR[flag][0]
            if any(key.startswith(flag + "_") for key in values) and not patch.get(
                native, row.get(native)
            ):
                raise UnsupportedBehaviour(
                    "Enable the attached icon, spark or gradient before setting its appearance."
                )
        if display.icon_side:
            vertical = str(patch.get("orientation", row["orientation"])).startswith("VERTICAL")
            sides = _sides(vertical, cooldown)
            if display.icon_side not in sides:
                raise UnsupportedBehaviour(
                    "Use left or right on horizontal bars and top or bottom on vertical bars."
                )
            patch["icon_side"] = "LEFT" if display.icon_side == sides[0] else "RIGHT"
        if display.name_text or display.time_text:
            parts = dict(_table(row["subRegions"]))
            indices = _labels(row)
            for name, style in (("name_text", display.name_text), ("time_text", display.time_text)):
                if not style:
                    continue
                if style.rotation not in (None, "NONE"):
                    raise UnsupportedBehaviour("Rotated bar labels are not supported.")
                if not style.model_dump(exclude_none=True):
                    raise AuraError("Specify a bar label setting.")
                if name not in indices and style.visible is False:
                    raise AuraError("There is no matching label to hide.")
                index = indices.get(name, len(parts) + 1)
                base = _table(parts[index]) if index in parts else _base_label(name, cooldown)
                parts[index] = text_style.patch(base, style)
            patch["subRegions"] = parts
    else:
        if display.format:
            patch["displayText"] = TOKENS[display.format]
        if display.font_size:
            patch["fontSize"] = display.font_size
        if display.time_format:
            if cooldown or patch.get("displayText", row["displayText"]) != "%p":
                raise UnsupportedBehaviour(
                    "Time units require standalone remaining-time text on an aura."
                )
            patch[TIME_KEY] = FORMATS[display.time_format]
    return patch


def patch(row: Table, display: Display) -> MutableTable:
    current = display_of(row)
    if not current or current.type != display.type:
        raise AuraError("Select an existing display of the same type to change its appearance.")
    changes = _changes(row, display)
    if not changes:
        raise AuraError("Specify at least one display setting to change.")
    return changes


def template(source: Table, display: Display, actual: Table) -> MutableTable:
    """Only accept fields validated by display_of. Retain exact channels and layer order."""
    base = (
        Bar(type="bar", direction=display.direction, progress=display.progress)
        if isinstance(display, Bar)
        else Text(type="text", format=display.format, font_size=display.font_size)
    )
    row = build(source, base, keep_size=True)
    bar = isinstance(display, Bar)
    keys = {k for k, _ in (BAR if bar else TEXT).values()} | set(BAR_COLORS if bar else TEXT_COLORS)
    keys.add("icon_side" if bar else TIME_KEY)
    row.update({k: actual[k] for k in keys if k in actual})
    if resources.is_resource(actual):
        settings = resources.read(actual).model_copy(update={"value_text": None})
        resources.bind(row, settings, actual)
    elif bar:
        parts = dict(_table(row["subRegions"]))
        for name, index in _labels(actual).items():
            parts[index] = text_style.template(
                _base_label(name, cooldowns.is_cooldown(actual)),
                _table(_table(actual["subRegions"])[index]),
            )
        row["subRegions"] = parts
    return row


def describe_display(
    display: Display, previous: Display | None = None, *, resource: bool = False
) -> str:
    if isinstance(display, Bar):
        direction = display.direction or "horizontal"
        if direction.endswith("_inverse"):
            direction = "reversed " + direction.removesuffix("_inverse")
        metric = "current / maximum" if resource else f"{display.progress or 'remaining'} time"
        result = f" A {direction} progress bar shows {metric} in {display.color or '#FF0000'}."
    else:
        content = (
            "the value"
            if resource
            else "the name"
            if display.format == "name"
            else "remaining time"
        )
        result = f" Standalone text shows {content} in {display.color or '#FFFFFF'} at {display.font_size or 18} px."
    prior = (
        previous.model_dump(exclude_none=True)
        if type(previous) is type(display) and previous
        else {}
    )
    values = display.model_dump(exclude_none=True)
    defaults = style_defaults(isinstance(display, Bar))
    for key in sorted(
        (values.keys() | prior.keys())
        - {"type", "direction", "progress", "format", "font_size", "color"}
    ):
        value = values.get(key, defaults.get(key, "default"))
        if value == prior.get(key):
            continue
        if key in LABELS and isinstance(value, dict):
            label = "Name" if key == "name_text" else "Remaining time"
            base = prior.get(key) or text_style.read(_base_label(key, False)).model_dump(
                exclude={"visible"}
            )
            result += " " + text_style.describe(
                label,
                {k: v for k, v in cast(dict[str, Any], value).items() if v != base.get(k)},
            )
        else:
            if isinstance(value, bool):
                value = "on" if value else "off"
            elif key in ("opacity", "alpha", "background_opacity", "shadow_opacity", "icon_zoom"):
                value = f"{100 * value:g}%"
            result += f" {key.replace('_', ' ').replace('color', 'colour').capitalize()} {value}."
    return result
