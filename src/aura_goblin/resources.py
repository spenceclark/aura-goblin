"""Native static health and power progress. No spell identity or timer bindings."""

from collections.abc import Mapping
from typing import Annotated, Literal, Self, cast, get_args

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, model_validator

from . import layouts, text_style
from .serialization import AuraError, MutableTable, Table, equal
from .validation import DesignError, UnsupportedBehaviour

type Kind = Literal["health", "primary", "mana", "rage", "focus", "energy", "combo_points"]
type Readout = Literal["current", "maximum", "current_max", "percent"]
# Types.lua, Private.power_types. Zero is a selected power type in Lua.
POWER: dict[Kind, int] = {"mana": 0, "rage": 1, "focus": 2, "energy": 3, "combo_points": 4}
LIMIT = "Resource conditions change bar fill, standalone text colour or whole-display alpha. Alpha 0 hides visually while the trigger stays active. Targets require percentages in combat. Actual trigger filters support player maximums and combo points only."
type Comparison = Literal["<", "<=", ">", ">=", "==", "~="]
type Metric = Literal["current", "percent", "deficit", "maximum"]
type Amount = Annotated[
    float,
    Field(
        ge=0,
        le=2147483647,
        allow_inf_nan=False,
        description="Percent 0–100 or whole resource units.",
    ),
]


def variables(health: bool) -> dict[Metric, str]:
    suffix = "health" if health else "power"
    return {
        "current": suffix,
        "percent": "percent" + suffix,
        "deficit": "deficit",
        "maximum": "max" + suffix,
    }


def format_amount(value: float) -> str:
    return str(int(value)) if value.is_integer() else str(value)


def check_amount(percent: bool, value: float) -> None:
    if percent and value > 100:
        raise ValueError("Choose a percentage from 0 to 100.")
    if not percent and not value.is_integer():
        raise ValueError("Use whole units for absolute resource amounts.")


class ResourceFilter(BaseModel):
    """Real trigger restriction. Only player maximums and player combo points support filters."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    metric: Metric
    op: Comparison
    value: Amount

    @model_validator(mode="after")
    def _range(self) -> Self:
        check_amount(self.metric == "percent", self.value)
        return self


def _list(value: object) -> object:
    return tuple(cast(list[object], value)) if isinstance(value, list) else value


class ResourceSettings(BaseModel):
    """Use primary to follow form changes or a fixed power to keep tracking it. Health is independent."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    kind: Kind | None = Field(
        default=None,
        description="Required on creation. Combo points are the player's points on the current target.",
    )
    unit: Literal["player", "target"] | None = None
    value: Readout | None = Field(
        default=None,
        description="Numeric text, default current. Bar fill always uses current / maximum.",
    )
    filters: (
        Annotated[tuple[ResourceFilter, ...], Field(max_length=8), BeforeValidator(_list)] | None
    ) = Field(
        default=None,
        description="Trigger active only while all filters pass. Player maximums or any combo point metric. Up to two per metric. [] clears. For styling use conditions.",
    )
    value_text: text_style.TextStyle | None = Field(
        default=None,
        description="Bar number only. Centred by default. Set visible=false for an unlabelled bar.",
    )


def _table(raw: object) -> Table:
    if not isinstance(raw, Mapping):
        raise AuraError("Invalid resource display.")
    return cast(Table, raw)


def is_resource(row: Table) -> bool:
    entries = row.get("triggers")
    entry = entries.get(1) if isinstance(entries, Mapping) else None
    trigger = entry.get("trigger") if isinstance(entry, Mapping) else None
    return (
        isinstance(trigger, Mapping)
        and trigger.get("type") == "unit"
        and trigger.get("event") in ("Health", "Power")
    )


def filter_metrics(kind: str, unit: str) -> tuple[Metric, ...]:
    if unit != "player":
        return ()
    if kind == "combo_points":
        return ("current", "percent", "deficit", "maximum")
    return ("maximum",)


def triggers(settings: ResourceSettings) -> Table:
    kind = settings.kind
    if not kind:
        raise DesignError("Choose health, primary power or a fixed resource.")
    unit = settings.unit or "player"
    if kind == "combo_points" and unit != "player":
        raise UnsupportedBehaviour(
            "Combo points track the player's points on the current target. Use unit=player."
        )
    trigger: MutableTable = {
        "type": "unit",
        "event": "Health" if kind == "health" else "Power",
        "unit": unit,
        "use_unit": True,
    }
    if kind in POWER:
        trigger.update(use_powertype=True, powertype=POWER[kind])
    for metric, name in variables(kind == "health").items():
        tests = [f for f in settings.filters or () if f.metric == metric]
        if not tests:
            continue
        if metric not in filter_metrics(kind, unit):
            raise UnsupportedBehaviour(
                "FA can filter the trigger only by player maximums or combo points. A condition using zero alpha can hide a display visually while it stays active."
            )
        if len(tests) > 2:
            raise DesignError("Choose at most two resource filters per metric.")
        trigger["use_" + name] = True
        trigger[name] = {i: format_amount(f.value) for i, f in enumerate(tests, 1)}
        trigger[name + "_operator"] = {i: f.op for i, f in enumerate(tests, 1)}
    return {1: {"trigger": trigger, "untrigger": {}}, "activeTriggerMode": -10}


def _filters(trigger: Table, kind: Kind) -> tuple[ResourceFilter, ...] | None:
    result: list[ResourceFilter] = []
    for metric, name in variables(kind == "health").items():
        if name not in trigger:
            continue
        values = _table(trigger[name])
        operators = _table(trigger.get(name + "_operator"))
        if not 1 <= len(values) <= 2:
            raise AuraError("Unexpected resource filter count.")
        for i in range(1, len(values) + 1):
            raw = values.get(i)
            if not isinstance(raw, str) or len(raw) > 32:
                raise AuraError("Invalid resource threshold.")
            try:
                result.append(
                    ResourceFilter.model_validate(
                        dict(metric=metric, op=operators.get(i), value=float(raw))
                    )
                )
            except ValueError:
                raise AuraError("Unknown resource filter.") from None
    return tuple(result) or None


def label(settings: ResourceSettings) -> str:
    assert settings.kind
    name = "primary power" if settings.kind == "primary" else settings.kind.replace("_", " ")
    return f"{(settings.unit or 'player').title()} {name}"


def _tokens(health: bool) -> dict[Readout, str]:
    return {
        "current": "%value",
        "maximum": "%total",
        "current_max": "%value / %total",
        "percent": "%percenthealth%%" if health else "%percentpower%%",
    }


def _binding(settings: ResourceSettings, bar: bool) -> MutableTable:
    field = "text_text" if bar else "displayText"
    token = _tokens(settings.kind == "health")[settings.value or "current"]
    data: MutableTable = {field: token}
    if settings.value == "percent":
        prefix = f"{field}_format_{token.strip('%')}"
        data.update(
            {
                prefix + "_format": "Number",
                prefix + "_decimal_precision": 0,
                prefix + "_round_type": "round",
                prefix + "_pad": False,
            }
        )
    else:
        for symbol in ("value", "total"):
            if "%" + symbol in token:
                data[f"{field}_format_{symbol}_format"] = "none"
    return data


def controls() -> dict[str, object]:
    return dict(
        kind=get_args(Kind.__value__),
        unit=["player", "target"],
        value=get_args(Readout.__value__),
        value_text=text_style.read(_layer(ResourceSettings())).model_dump(exclude={"rotation"}),
    )


def _layer(settings: ResourceSettings) -> MutableTable:
    part = layouts.subtext("", 12, 0, {1: 1, 2: 1, 3: 1, 4: 1})
    part.update(
        anchor_point="CENTER", text_selfPoint="CENTER", text_justify="CENTER", text_anchorXOffset=0
    )
    part.update(_binding(settings, True))
    return part


def read(row: Table) -> ResourceSettings:
    trigger = _table(_table(_table(row.get("triggers")).get(1)).get("trigger"))
    kind: Kind = "health"
    if trigger.get("event") == "Power":
        kind = cast(
            Kind, next((k for k, v in POWER.items() if trigger.get("powertype") == v), "primary")
        )
    unit = trigger.get("unit")
    if unit not in ("player", "target"):
        raise AuraError("Unknown resource unit.")
    bar = row.get("regionType") == "aurabar"
    layer = _table(_table(row.get("subRegions")).get(3)) if bar else row
    token = layer.get("text_text" if bar else "displayText")
    value = next((k for k, v in _tokens(kind == "health").items() if token == v), None)
    if value is None:
        raise AuraError("Unknown resource text binding.")
    settings = ResourceSettings(
        kind=kind,
        unit=unit,
        value=cast(Readout, value),
        filters=_filters(trigger, kind),
        value_text=text_style.read(layer) if bar else None,
    )
    if not equal(triggers(settings), _table(row["triggers"])):
        raise AuraError("Unrecognised resource trigger or filters.")
    return settings


def bind(
    row: MutableTable,
    settings: ResourceSettings,
    prior: Table | None = None,
    *,
    editing: bool = False,
) -> None:
    """Resolve the numeric field and its formatter together, preserving the label's style."""
    bar = row["regionType"] == "aurabar"
    row["triggers"] = triggers(settings)
    if bar:
        layer = _layer(settings)
        if prior:
            original = _table(_table(prior["subRegions"])[3])
            if editing:
                layer = dict(original)
                for key in _binding(read(prior), True):
                    layer.pop(key, None)
                layer.update(_binding(settings, True))
            else:
                layer = text_style.template(layer, original)
        if settings.value_text:
            if settings.value_text.rotation not in (None, "NONE"):
                raise UnsupportedBehaviour("Rotated bar labels are not supported.")
            layer = text_style.patch(layer, settings.value_text)
        row["subRegions"] = {**_table(row["subRegions"]), 3: layer}
    else:
        if settings.value_text:
            raise DesignError(
                "Style standalone resource text with display font and colour fields. value_text is for bar labels."
            )
        if prior:
            for key in _binding(read(prior), False):
                row.pop(key, None)
        row.update(_binding(settings, False))


def patch(row: Table, change: ResourceSettings) -> MutableTable:
    current = read(row)
    settings = ResourceSettings(
        kind=change.kind or current.kind,
        unit=change.unit or current.unit,
        value=change.value or current.value,
        value_text=change.value_text,
        filters=current.filters if change.filters is None else change.filters,
    )
    result = dict(row)
    bind(result, settings, row, editing=True)
    return result


def describe(settings: ResourceSettings, previous: ResourceSettings | None = None) -> str:
    shown = {
        "current": "the current value",
        "maximum": "the maximum",
        "current_max": "current and maximum values",
        "percent": "the percentage",
    }[settings.value or "current"]
    result = f"Tracks {label(settings).lower()}."
    if not settings.value_text or settings.value_text.visible:
        result += f" Shows {shown}."
    if settings.filters:
        result += (
            " Active only when "
            + " and ".join(
                f"{f.metric} {f.op} {format_amount(f.value)}"
                + ("%" if f.metric == "percent" else "")
                for f in settings.filters
            )
            + "."
        )
    elif previous and previous.filters:
        result += " Removed resource filters."
    if settings.kind == "primary":
        result += " Follows changes to the active power type."
    if settings.kind == "combo_points":
        result += " Uses the current target."
    if settings.value_text:
        base = (
            previous.value_text
            if previous and previous.value_text
            else text_style.read(_layer(settings))
        )
        delta = text_style.differences(settings.value_text, base)
        if previous is None:
            delta.update(anchor=settings.value_text.anchor, size=settings.value_text.size)
        if info := text_style.describe("Value", delta):
            result += " " + info
    return result
