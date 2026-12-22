"""Ordered, unlinked FA rules. Only the adapter handles numeric subregion paths."""

from collections.abc import Mapping
from typing import Annotated, Literal, Self, cast

from pydantic import BaseModel, BeforeValidator, ConfigDict, Field, ValidationError, model_validator

from . import catalogue, cooldowns, regions, resources, text_style
from .serialization import AuraError, MutableTable, Table, Value, equal
from .validation import DesignError, UnsupportedBehaviour

TIMES = {
    "remaining_seconds": "faAuraRemaining",
    "remaining_percent": "faAuraRemainingPercent",
    "elapsed_seconds": "faAuraElapsed",
    "elapsed_percent": "faAuraElapsedPercent",
    "total_seconds": "faAuraTotal",
}
STATES = {
    "present": ("faAuraActive", 1),
    "missing": ("faAuraActive", 0),
    "ready": ("onCooldown", 0),
    "on_cooldown": ("onCooldown", 1),
}


class _Spec(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


class ColorEffect(_Spec):
    property: Literal[
        "icon_color",
        "bar_color",
        "background_color",
        "text_color",
        "timer_color",
        "name_color",
        "count_color",
        "border_color",
    ]
    value: regions.RGB = Field(
        description="Opaque #RRGGBB. text_color is standalone, timer_color targets a %p layer."
    )


class ToggleEffect(_Spec):
    property: Literal[
        "timer_visible", "name_visible", "count_visible", "border_visible", "desaturate"
    ]
    value: bool


class AlphaEffect(_Spec):
    property: Literal["alpha"]
    value: float = Field(ge=0, le=1, allow_inf_nan=False)


type Effect = ColorEffect | ToggleEffect | AlphaEffect


def _array(value: object) -> object:
    return tuple(cast(list[object], value)) if isinstance(value, list) else value


class Rule(_Spec):
    """State checks omit op/value. Time checks require both and affect only aura time digits."""

    model_config = ConfigDict(
        json_schema_extra={
            "if": {"properties": {"when": {"enum": list(TIMES)}}},
            "then": {
                "required": ["op", "value"],
                "properties": {
                    "op": {"type": "string"},
                    "value": {"type": "number"},
                    "effects": {
                        "items": {
                            "properties": {
                                "property": {
                                    "enum": ["timer_color", "timer_visible", "text_color"]
                                },
                            }
                        }
                    },
                },
            },
            "else": {"properties": {"op": {"type": "null"}, "value": {"type": "null"}}},
        }
    )

    when: Literal[
        "present",
        "missing",
        "ready",
        "on_cooldown",
        "remaining_seconds",
        "remaining_percent",
        "elapsed_seconds",
        "elapsed_percent",
        "total_seconds",
    ]
    op: Literal["<", ">="] | None = None
    value: float | None = Field(
        default=None, ge=0, le=86400, allow_inf_nan=False, description="Seconds or percent (0–100)."
    )
    effects: Annotated[
        tuple[Effect, ...], Field(min_length=1, max_length=8), BeforeValidator(_array)
    ]

    @model_validator(mode="after")
    def check_rule(self) -> Self:
        if self.when in TIMES:
            if self.op is None or self.value is None:
                raise ValueError("Time rules require a comparison and a threshold.")
            if self.when.endswith("_percent") and self.value > 100:
                raise ValueError("Percentages must be between 0 and 100.")
        elif self.value is not None or self.op is not None:
            raise ValueError("State rules have no threshold or comparison.")
        if len({e.property for e in self.effects}) != len(self.effects):
            raise ValueError("Set each property once per condition.")
        return self


class ResourceColor(_Spec):
    property: Literal["bar_color", "text_color"]
    value: regions.RGB = Field(
        description="Opaque #RRGGBB. bar_color is the fill. text_color is standalone only."
    )


RESOURCE_METRICS: dict[str, resources.Metric] = {
    "resource_current": "current",
    "resource_percent": "percent",
    "resource_deficit": "deficit",
}


class ResourceRule(_Spec):
    """Compare the tracked resource. Deficit means maximum minus current. Alpha 0 hides visually and leaves tracking active."""

    when: Literal["resource_percent", "resource_current", "resource_deficit"]
    op: resources.Comparison
    value: resources.Amount
    effects: Annotated[
        tuple[ResourceColor | AlphaEffect, ...],
        Field(min_length=1, max_length=2),
        BeforeValidator(_array),
    ]

    @model_validator(mode="after")
    def _check(self) -> Self:
        resources.check_amount(self.when == "resource_percent", self.value)
        if len({e.property for e in self.effects}) != len(self.effects):
            raise ValueError("Set each property once per condition.")
        return self


type ResourceRules = Annotated[
    tuple[ResourceRule, ...], Field(max_length=8), BeforeValidator(_array)
]
type Rules = Annotated[
    tuple[Rule | ResourceRule, ...], Field(max_length=8), BeforeValidator(_array)
]

ROOTS = {
    "icon": {"icon_color": "color", "desaturate": "desaturate"},
    "aurabar": {
        "bar_color": "barColor",
        "background_color": "backgroundColor",
        "icon_color": "icon_color",
    },
    "text": {"text_color": "color"},
}


def allowed(when: str, region: str) -> set[str]:
    """Shared by discovery and compilation. Layer existence is checked separately."""
    if when in RESOURCE_METRICS:
        return {"alpha", "bar_color" if region == "aurabar" else "text_color"}
    if when in TIMES:
        return {"text_color"} if region == "text" else {"timer_color", "timer_visible"}
    result = {"alpha", *ROOTS[region]}
    if region == "icon":
        result.update(("border_visible", "border_color"))
        if when in ("on_cooldown", "ready"):
            result.update(("count_color", "count_visible"))
        if when == "missing":
            # Always-visible aura reminders have a mandatory grey shortcut.
            result.discard("desaturate")
    if region == "aurabar":
        result.update(("name_color", "name_visible"))
    if region != "text" and when != "missing":
        result.update(("timer_color", "timer_visible"))
    return result


def _table(raw: object) -> Table:
    if not isinstance(raw, Mapping):
        raise AuraError("Malformed condition or layer.")
    return cast(Table, raw)


def _paths(row: Table) -> dict[str, str]:
    region = str(row["regionType"])
    paths = {"alpha": "alpha", **ROOTS.get(region, {})}
    if region == "aurabar" and not row.get("icon"):
        paths.pop("icon_color")
    layers = _table(row.get("subRegions"))
    borders: list[int] = []
    for i in range(1, len(layers) + 1):
        part = _table(layers.get(i))
        if part.get("type") == "subborder":
            borders.append(i)
        if part.get("type") != "subtext":
            continue
        token = str(part.get("text_text"))
        label = {"%p": "timer", "%n": "name"}.get(token)
        if token.startswith("%") and token.endswith(".stacks"):
            label = "count"
        if label:
            for field in ("visible", "color"):
                paths[f"{label}_{field}"] = f"sub.{i}.text_{field}"
    if len(borders) == 1:
        for field in ("visible", "color"):
            paths[f"border_{field}"] = f"sub.{borders[0]}.border_{field}"
    return paths


def _number(value: float) -> int | float:
    return int(value) if value.is_integer() else value


def _check(rule: Rule | ResourceRule, row: Table) -> Table:
    if resources.is_resource(row):
        if not isinstance(rule, ResourceRule):
            raise UnsupportedBehaviour(resources.LIMIT)
        source = resources.read(row)
        if (
            source.unit == "target"
            and rule.when != "resource_percent"
            and _table(row["load"]).get(catalogue.load_field("combat")) is not False
        ):
            raise UnsupportedBehaviour(
                "FA needs a readable maximum for target current or deficit checks. Use a percentage or explicitly restrict loading to outside combat."
            )
        return {
            "trigger": 1,
            "variable": resources.variables(source.kind == "health")[RESOURCE_METRICS[rule.when]],
            "op": rule.op,
            "value": _number(rule.value),
        }
    if isinstance(rule, ResourceRule):
        raise UnsupportedBehaviour("Resource thresholds require a health or power display.")
    if cooldowns.is_cooldown(row):
        if rule.when not in ("on_cooldown", "ready"):
            raise UnsupportedBehaviour("Cooldown rules support ready and on_cooldown only.")
        if cooldowns.show(row) != "always":
            raise DesignError("Use show=always for ready and on_cooldown rules.")
    else:
        if rule.when in ("on_cooldown", "ready"):
            raise UnsupportedBehaviour(
                "A Modern aura has present and missing states, not cooldown states."
            )
        trigger = _table(_table(_table(row.get("triggers")).get(1)).get("trigger"))
        mode = trigger.get("secretShowOn")
        if rule.when == "missing" and mode == "showOnActive":
            raise DesignError(
                "A missing rule needs visibility=always or missing on a supported aura icon."
            )
        if mode == "showOnMissing" and rule.when != "missing":
            raise DesignError("Present and timed rules need a visible active aura.")
    if rule.when in TIMES:
        assert rule.value is not None and rule.op
        return {
            "trigger": 1,
            "variable": TIMES[rule.when],
            "op": rule.op,
            "value": _number(rule.value),
        }
    variable, state = STATES[rule.when]
    return {"trigger": 1, "variable": variable, "value": state}


def apply(row: Table, rules: Rules) -> MutableTable:
    """Append only after all layers and shortcuts have reached their final positions."""
    if not rules:
        return dict(row)
    region = str(row["regionType"])
    if region not in ROOTS:
        raise AuraError("Unrecognised condition target.")
    paths = _paths(row)
    native = dict(_table(row.get("conditions")))
    reserved = {
        str(_table(change).get("property"))
        for cond in native.values()
        for change in _table(_table(cond).get("changes")).values()
    }
    basis: set[str] = set()
    if paths.get("timer_color") in reserved:
        basis.add("remaining_seconds")
    present: set[str] = set()
    for rule in rules:
        check = _check(rule, row)
        changes: MutableTable = {}
        for effect in rule.effects:
            key = effect.property
            if key not in allowed(rule.when, region):
                if isinstance(rule, ResourceRule):
                    raise UnsupportedBehaviour(resources.LIMIT)
                if rule.when in TIMES:
                    raise UnsupportedBehaviour(
                        "FA time thresholds can style only remaining-time text. Expiry glow uses glow_below. Whole-display tint is unavailable at a time threshold."
                    )
                raise UnsupportedBehaviour("This effect is unavailable for that display and state.")
            if key not in paths:
                raise DesignError(
                    "Add the referenced layer first or in the same edit. Use countdown, bar time_text or name_text, inventory_count, an attached icon or exactly one border."
                )
            prop = paths[key]
            if prop in reserved:
                raise DesignError(
                    "A shortcut already controls this property. Clear the shortcut before using a rule for it."
                )
            if rule.when in TIMES:
                if region == "text" and row.get("displayText") != "%p":
                    raise DesignError("Standalone time conditions require remaining-time text.")
                basis.add(rule.when)
            if rule.when == "present":
                present.add(key)
            value: Value = (
                regions.rgba(effect.value)
                if isinstance(effect, ColorEffect | ResourceColor)
                else _number(effect.value)
                if isinstance(effect, AlphaEffect)
                else effect.value
            )
            changes[len(changes) + 1] = {"property": prop, "value": value}
        # FA's explicit independent form distinguishes these from the compact shortcuts.
        native[len(native) + 1] = {"linked": False, "check": check, "changes": changes}
    if len(basis) > 1:
        raise UnsupportedBehaviour(
            "FA uses one time basis per countdown. Use one of remaining seconds, remaining percent, elapsed seconds, elapsed percent or total seconds."
        )
    if basis and present.intersection({"timer_color", "timer_visible", "text_color"}):
        raise DesignError(
            "Use the base text style with timed rules instead of a present override on the same property."
        )
    return {**row, "conditions": native}


def _read(raw: Table, names: dict[str, str], row: Table) -> Rule | ResourceRule:
    check = _table(raw.get("check"))
    variable = check.get("variable")
    data: dict[str, object] = {}
    for name, native in TIMES.items():
        if variable == native:
            data.update(when=name, op=check.get("op"), value=check.get("value"))
    for name, pair in STATES.items():
        if (variable, check.get("value")) == pair:
            data.update(when=name)
    changes = _table(raw.get("changes"))
    if len(changes) > 8:
        raise AuraError("Too many effects.")
    effects: list[dict[str, object]] = []
    for i in range(1, len(changes) + 1):
        change = _table(changes.get(i))
        key = names.get(str(change.get("property")))
        value = change.get("value")
        if key and key.endswith("_color"):
            value = text_style.hex_rgb(text_style.channels(value))
        effects.append(dict(property=key, value=value))
    if resources.is_resource(row):
        native_names = resources.variables(resources.read(row).kind == "health")
        when = next(
            (k for k, metric in RESOURCE_METRICS.items() if native_names[metric] == variable), None
        )
        return ResourceRule.model_validate(
            dict(when=when, op=check.get("op"), value=check.get("value"), effects=effects)
        )
    return Rule.model_validate({**data, "effects": effects})


def split(row: Table) -> tuple[Table, Rules]:
    """Require a lossless rebuild. Never retain unchecked native checks or property paths."""
    entries = _table(row.get("conditions"))
    if len(entries) > 12:
        raise AuraError("Too many display conditions.")
    rules: list[Rule | ResourceRule] = []
    base: MutableTable = {}
    names: dict[str, str] = {}
    for i in range(1, len(entries) + 1):
        entry = _table(entries.get(i))
        if entry.get("linked") is not False:
            if rules:
                raise AuraError("Unexpected condition order.")
            base[i] = entry
            continue
        if not names:
            names = {v: k for k, v in _paths(row).items()}
        try:
            rules.append(_read(entry, names, row))
        except ValidationError:
            raise AuraError("Unrecognised display rule.") from None
    if not rules:
        return row, ()
    clean: Table = {**row, "conditions": base}
    result = tuple(rules)
    if len(result) > 8 or not equal(row, apply(clean, result)):
        raise AuraError("Unrecognised native conditions.")
    return clean, result


def describe(rules: Rules) -> list[str]:
    lines: list[str] = []
    for rule in rules:
        if isinstance(rule, ResourceRule):
            units = "%" if rule.when == "resource_percent" else ""
            metric = "Deficit" if rule.when == "resource_deficit" else "Current value"
            rendered: list[str] = []
            for change in rule.effects:
                if isinstance(change, AlphaEffect):
                    rendered.append(
                        f"opacity {change.value * 100:g}%"
                        if change.value
                        else "invisible, still tracking"
                    )
                else:
                    rendered.append(
                        ("bar fill " if change.property == "bar_color" else "text colour ")
                        + change.value
                    )
            lines.append(
                f"{metric} {rule.op} {resources.format_amount(rule.value)}{units} → {', '.join(rendered)}."
            )
            continue
        title = rule.when.replace("_", " ").capitalize()
        if rule.value is not None:
            title += f" {rule.op} {rule.value:g}"
        effects = ", ".join(f"{e.property.replace('_', ' ')} {e.value}" for e in rule.effects)
        lines.append(f"{title} → {effects}.")
    return lines
