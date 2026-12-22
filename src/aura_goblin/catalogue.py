"""Read the verified offline FA catalogue. Only reviewed mappings are writable."""

import hashlib
import json
import math
from collections.abc import Mapping
from decimal import Decimal
from pathlib import Path
from typing import Any, get_args

from . import aura_filters, borders, class_load, duration, icon_style, text_style
from .compatibility import PACK
from .serialization import AuraError


def load(path: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(path.read_bytes())
    identifier = data.pop("id")
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:12]
    if (
        data["commit"] != PACK.commit
        or data["schema"] != PACK.schema_version
        or data["addon"] != PACK.addon
        or identifier != f"fa-{PACK.addon}-catalogue-{digest}"
    ):
        raise RuntimeError("FA catalogue verification failed.")
    return {"id": identifier, **data}


_DATA = load(Path(__file__).with_name("packs") / "fa-catalogue.json")
ID: str = _DATA["id"]
_ICON: dict[str, dict[str, Any]] = _DATA["regions"]["icon"]["properties"]
PROPERTY_IDS = tuple(key for key, field in _ICON.items() if field.get("writable") is True)
_LOAD = {arg["name"]: arg for arg in _DATA["load"] if arg.get("writable") is True}
LOAD_IDS = tuple(name for name, arg in _LOAD.items() if arg["type"] == "tristate")


def displays() -> dict[str, Any]:
    """Public builder settings, without native import paths or format tokens."""
    from . import regions

    options: dict[str, Any] = {}
    for region in _DATA["regions"].values():
        if builder := region.get("builder"):
            fields: dict[str, Any] = {}
            for name, field in builder["fields"].items():
                fields[name] = {
                    k: field[k] for k in ("default", "minimum", "maximum") if k in field
                }
                if "values" in field:
                    fields[name]["enum"] = list(field["values"])
            fields.update(regions.controls(builder["type"]))
            options[builder["type"]] = dict(
                label=builder["label"], fields=fields, sources=builder["sources"]
            )
    return options


def load_field(key: str) -> str:
    return _LOAD[key]["field"]


def load_label(key: str) -> str:
    return _LOAD[key]["label"]


def validate_load(values: Mapping[str, object]) -> None:
    if not values:
        raise AuraError("Choose at least one load setting.")
    for key, value in values.items():
        if key == "class":
            if not isinstance(value, str) or (
                value != "clear" and value not in class_load.STARTER_SPEC
            ):
                raise AuraError("Choose a player class or clear the filter.")
            continue
        if key not in LOAD_IDS or (type(value) is not bool and value != "clear"):
            raise AuraError("Choose a supported load filter and require, exclude or clear it.")


def load_schema() -> dict[str, Any]:
    selector = _LOAD["class_and_spec"]
    return {
        "type": "object",
        "description": "Load only when all specified player states match. False excludes, clear removes a filter. For a HUD apply to each member.",
        "properties": {
            **{key: {"title": load_label(key), "enum": [True, False, "clear"]} for key in LOAD_IDS},
            selector["key"]: {
                "title": selector["label"],
                "enum": [*class_load.STARTER_SPEC, "clear"],
            },
        },
        "minProperties": 1,
        "additionalProperties": False,
    }


def equipment_slots() -> tuple[int, ...]:
    return tuple(_DATA["enums"]["item_slot_types"]["keys"])


def slot_label(slot: int) -> str:
    if type(slot) is not int or slot not in equipment_slots():
        raise AuraError("Select an available equipment slot.")
    label = _DATA["enums"]["item_slot_types"]["labels"][str(slot)]
    return f"{label} (slot {slot})"


def defaults() -> dict[str, bool | float]:
    return {key: _ICON[key]["default"] for key in PROPERTY_IDS}


def label(key: str) -> str:
    return _ICON[key]["label"]


def is_fraction(key: str) -> bool:
    return _ICON[key].get("unit") == "fraction"


def validate_properties(properties: Mapping[str, object], *, region: str = "icon") -> None:
    if region != "icon" or not properties:
        raise AuraError("Select a supported icon and at least one native setting.")
    for key, value in properties.items():
        if key not in PROPERTY_IDS:
            raise AuraError("That property is unavailable for this icon.")
        field = _ICON[key]
        if field["type"] == "boolean" and isinstance(value, bool):
            continue
        if (
            field["type"] == "number"
            and isinstance(value, int | float)
            and not isinstance(value, bool)
            and field["minimum"] <= value <= field["maximum"]
            and math.isfinite(value)
            and Decimal(str(value)) % Decimal(str(field["step"])) == 0
        ):
            continue
        raise AuraError(f"Invalid value for {label(key)}. Check the available settings.")


def schema() -> dict[str, Any]:
    fields: dict[str, Any] = {}
    for key in PROPERTY_IDS:
        field = _ICON[key]
        definition = {"title": label(key), "type": field["type"], "default": field["default"]}
        if field["type"] == "number":
            definition.update(
                minimum=field["minimum"],
                maximum=field["maximum"],
                multipleOf=field["step"],
                description=field.get("unit", "number"),
            )
        fields[key] = definition
    return dict(type="object", properties=fields, minProperties=1, additionalProperties=False)


MAX_LOOKUP = 2048


def _conditions(
    selected: str | None, region: str | None = None, resource: Mapping[str, object] | None = None
) -> dict[str, dict[str, Any]]:
    from . import conditions

    if selected == "resource":
        from . import resources

        names = resources.variables(not resource or resource.get("kind") == "health")
        targets = ["aurabar", "text"] if not region else ["aurabar" if region == "bar" else region]
        return {
            names[metric]: dict(
                label=f"{when} threshold {names['current'] if metric != 'deficit' else 'health power'}",
                writable=True,
                via="conditions",
                when=when,
                comparisons=list(get_args(resources.Comparison.__value__)),
                units="0–100%" if metric == "percent" else "whole units",
                properties=sorted(
                    set[str]().union(*(conditions.allowed(when, t) for t in targets))
                ),
                restriction="Alpha 0 hides visually, tracking continues."
                if metric == "percent"
                else "Target requires load.combat=false. Deficit is maximum minus current.",
            )
            for when, metric in conditions.RESOURCE_METRICS.items()
        }
    facts = _DATA["conditions"]
    variables = facts["durationVariables"]["keys"] + facts["nativeVariables"]["keys"]
    effects = facts["elementProperties"]["keys"]
    rules: dict[str, dict[str, Any]] = {
        variable: {"reason": "No reviewed condition mapping."} for variable in variables
    }
    if (
        "faAuraRemaining" in rules
        and "glow" in effects["subglow"]
        and "text_color" in effects["subtext"]
    ):
        rules["faAuraRemaining"] = {
            "label": "Aura remaining seconds, glow and countdown text colour",
            "for": "aura",
            "shortcut_operator": "<",
            "effects": {"glow_below": "glow", "countdown.red_below": "red digits"},
            "writable": selected != "cooldown",
        }
    if "faAuraActive" in rules and "glow" in effects["subglow"]:
        rules["faAuraActive"] = {
            "label": "Glow when missing (aura absent)",
            "via": "glow_when_missing",
            "for": "aura",
            "writable": selected in (None, "aura"),
            "example": {"visibility": "always", "glow_when_missing": True},
            "restriction": "Aura icons supporting always or missing visibility only.",
        }
    if "desaturate" in facts["rootProperties"]["keys"]["icon"]:
        rules["onCooldown"] = {
            "label": "Grey when ready or grey on cooldown (desaturate)",
            "via": "grey_when",
            "for": "cooldown",
            "writable": selected in (None, "cooldown"),
            "values": {
                "on_cooldown": "Colour when ready, grey on cooldown",
                "ready": "Grey when ready, colour on cooldown",
                "never": "Always in colour",
            },
            "restriction": "Icons only. Timer state does not establish item stock or usability.",
        }
    if region and region != "icon":
        rules["faAuraRemaining"] = {}
        for name in ("faAuraActive", "onCooldown"):
            if name in rules:
                rules[name]["writable"] = False
    target = "aurabar" if region == "bar" else region or "icon"
    if target not in conditions.ROOTS:
        return {}
    for when, native in conditions.TIMES.items():
        if native not in variables:
            continue
        entry = rules.setdefault(native, {})
        entry.update(
            label=entry.get("label") or "Aura " + when.replace("_", " "),
            writable=selected != "cooldown",
            via="conditions",
            when=when,
            comparisons=["<", ">="],
            units="0–100%" if when.endswith("_percent") else "seconds",
            properties=sorted(conditions.allowed(when, target)),
            restriction="One time basis per remaining-time text. Cannot tint a whole icon or bar.",
        )
        entry.pop("reason", None)
    for when, (variable, value) in conditions.STATES.items():
        cooldown = variable == "onCooldown"
        if not cooldown and variable not in variables:
            continue
        writable = selected is None or (selected == "cooldown") == cooldown
        if when == "missing":
            writable = writable and selected in (None, "aura") and target == "icon"
        rules[f"{variable}={value}"] = dict(
            label=when.replace("_", " "),
            writable=writable,
            via="conditions",
            when=when,
            properties=sorted(conditions.allowed(when, target)),
            restriction=(
                "Requires show=always. The client can restrict cooldown checks in combat."
                if cooldown
                else "Requires a supported icon with visibility=always or missing."
                if when == "missing"
                else "Requires a visible active aura."
            ),
        )
    return rules


def _subregions(selected: str | None, item_id: int | None) -> dict[str, dict[str, Any]]:
    """Only advertise typed adapters. FA's raw subregion paths stay read-only."""
    result = _border_fields()
    conditions = _conditions(selected)
    expiry = conditions.get("faAuraRemaining", {}).get("effects")
    for region, facts in _DATA["subregions"].items():
        for key, prop in facts["properties"].items():
            entry: dict[str, Any] = {"writable": False, "reason": prop["reason"]}
            if expiry and (region, key) == ("subglow", "glow"):
                entry = dict(
                    via="glow_below",
                    label="Expiry glow below remaining seconds",
                    requires="aura",
                    writable=selected != "cooldown",
                )
                if conditions.get("faAuraActive", {}).get("writable"):
                    entry["missing_via"] = "glow_when_missing"
            if prop.get("via") == "inventory_count":
                entry.update(
                    label="Inventory count · Item Count · quantity in bags",
                    via=prop["via"],
                    writable=selected in (None, "cooldown"),
                    requires="cooldown",
                    input="item_id",
                    restriction="Excludes bank and charges. Does not filter visibility.",
                )
                if item_id is not None and entry["writable"]:
                    entry["example"] = {prop["via"]: item_id}
            result[f"{region}.{key}"] = entry
    # Some style properties are static SubText settings, absent from the condition list.
    fields: dict[str, tuple[str, ...]] = {key: (name,) for name, key in text_style.FIELDS.items()}
    for key, rgb, alpha in text_style.COLORS:
        fields[key] = (rgb, alpha)
    for key, names in fields.items():
        label = "font size" if names == ("size",) else " ".join(names).replace("_", " ")
        entry = dict(
            label=f"Countdown {label}", via=f"countdown.{names[0]}", writable=True, requires="icon"
        )
        if selected in (None, "cooldown"):
            entry.update(
                label=f"Countdown and quantity {label}", count_via=f"count_text.{names[0]}"
            )
        if len(names) > 1:
            entry["opacity"] = f"countdown.{names[1]}"
            if "count_via" in entry:
                entry["count_opacity"] = f"count_text.{names[1]}"
        if key == "text_color" and expiry and selected != "cooldown":
            entry["warning"] = "countdown.red_below"
        result[f"subtext.{key}"] = entry
    for name, field in icon_style.GlowStyle.model_fields.items():
        if name == "target":
            continue
        key = "glowColor" if name == "color" else name
        result["subglow." + key] = dict(
            label=field.description or "Glow type (buttonOverlay, Pixel, ACShine, Proc)",
            via="glow_style." + name,
            requires="Enabled aura glow",
            writable=selected != "cooldown",
        )
    result["subglow.useGlowColor"] = dict(
        label="Custom glow colour or default",
        via="glow_style.color",
        requires="Enabled aura glow",
        writable=selected != "cooldown",
    )
    return result


def _icon_fields() -> dict[str, dict[str, Any]]:
    return {
        key: dict(label=field.description, via="icon_style." + key, writable=True, requires="icon")
        for key, field in icon_style.IconStyle.model_fields.items()
    }


def _border_fields() -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {
        "subborder": dict(
            label="Icon border, frame, outline, borderless",
            via="border",
            writable=True,
            requires="icon",
            description=borders.GUIDANCE,
        ),
    }
    for field, key in {**borders.FIELDS, "color": "border_color"}.items():
        result["subborder." + key] = dict(
            label="Border " + field.replace("_", " "),
            via="border." + field,
            writable=True,
            requires="icon",
        )
    result["subborder.border_color"].update(
        label="Border colour and opacity", opacity="border.opacity"
    )
    return result


def _display_lookup(words: list[str], selected: str | None) -> dict[str, dict[str, Any]]:
    """Keep broad lookups small and expose native names on targeted searches."""
    results: dict[str, dict[str, Any]] = {}
    for name, entry in displays().items():
        fields = entry.pop("fields")
        matching: dict[str, Any] = {}
        writable = False
        general = all(w in f"{name} {entry['label']}".casefold() for w in words)
        for key, info in fields.items():
            terms = f"{name} {entry['label']} {key} {info.get('native', '')}".casefold().replace(
                "_", " "
            )
            if not general and not all(w in terms for w in words):
                continue
            if selected == "resource" and (
                key in ("format", "progress", "time_format", "name_text", "time_text")
                or key.startswith("icon")
            ):
                continue
            required = info.get("source")
            if (
                required
                and selected
                and required != ("cooldown" if selected in ("cooldown", "resource") else "aura")
            ):
                if not general:
                    matching[key] = dict(writable=False, requires=required)
                continue
            writable = True
            if general:
                matching[key] = required or info.get("type", "value")
            else:
                matching[key] = {k: v for k, v in info.items() if k != "default"}
                if info.get("type") == "layer":
                    matching[key]["fields"] = list(info["default"])
        if matching:
            results[name] = dict(writable=writable, via="display", fields=matching, **entry)
    return results


def discover(
    component: str,
    query: str,
    *,
    selected: str | None = None,
    item_id: int | None = None,
    region: str | None = None,
    resource: Mapping[str, object] | None = None,
) -> dict[str, Any]:
    """Search factual metadata only. Source snippets and callbacks stay offline."""
    matches: list[dict[str, Any]] = []
    result: dict[str, Any] = {
        "catalogue": ID,
        "scope": "Writable means editable in AuraGoblin. This catalogue covers a subset of ForeverAuras.",
        "matches": matches,
    }
    words = query.casefold().replace("_", " ").split()
    source: dict[str, dict[str, Any]]
    if component == "icon":
        source = _ICON | _icon_fields() | _border_fields()
    elif component == "trigger":
        from . import resources

        source = _DATA["triggers"].copy()
        for event, kinds in (("Health", ["health"]), ("Power", ["primary", *resources.POWER])):
            source[event] = dict(
                label=event + " " + " ".join(kinds),
                via="resource",
                writable=True,
                kinds=kinds,
                units=["player", "target"],
                display=["bar", "text"],
                value=["current", "maximum", "current_max", "percent"],
                filters="resource.filters (AND, up to two per metric)",
                restriction=resources.LIMIT,
            )
        source["Cooldown Progress (Spell)"] = {"writable": True, "inputs": ["spell"]}
        source["Aura (Modern) Total Duration"] = {
            "writable": True,
            "via": "match_by_duration",
            "create": "duration_aura",
            "inputs": duration.TotalDuration.model_json_schema()["properties"],
            "restriction": "Active buffs or debuffs only. Replaces spell matching. "
            + duration.WARNING,
        }
        source["Aura (Modern) Dispel types"] = {
            "writable": True,
            "via": "aura_filters",
            "inputs": ["include_dispel_types", "exclude_dispel_types"],
            "values": aura_filters.DISPELS,
            "restriction": "Any included type, excluding listed types. Enrage is distinct from no dispel type.",
        }
        source["Aura (Modern) Aura flags"] = {
            "writable": True,
            "via": "aura_filters",
            "inputs": ["aura_flags"],
            "buff_only": sorted(aura_filters.BUFF_ONLY),
            "debuff_only": sorted(aura_filters.DEBUFF_ONLY),
            "either": sorted(
                aura_filters.FLAGS.keys() - aura_filters.BUFF_ONLY - aura_filters.DEBUFF_ONLY
            ),
            "restriction": "True requires, false excludes, omit for either. All must match the same aura.",
        }
    elif component == "condition":
        source = _conditions(selected, region, resource)
        if not selected and region in (None, "bar", "text"):
            for kind in ("health", "power"):
                source.update(_conditions("resource", region, {"kind": kind}))
    elif component == "display":
        source = _display_lookup(words, selected)
        if words and not region:
            # Icon overlays and standalone text have different writable paths.
            source = _subregions(selected, item_id) | source
    elif component == "subregion":
        source = _subregions(selected, item_id)
    elif component == "load":
        source = {
            key: (
                dict(writable=True, via="load", **load_schema()["properties"][key])
                if arg.get("writable")
                else dict(
                    type=arg["type"],
                    writable=False,
                    reason="AuraGoblin has no reviewed load mapping.",
                )
            )
            for arg in _DATA["load"]
            if arg["name"] != "class"
            for key in [arg.get("key", arg["name"])]
        }
    else:
        raise AuraError("Unknown FA component.")
    for key, entry in sorted(
        source.items(),
        key=lambda pair: (
            not pair[1].get("writable"),
            component == "condition" and pair[0].casefold() != query.casefold(),
        ),
    ):
        item: dict[str, Any]
        title = str(entry.get("label") or entry.get("title") or key)
        terms = f"{key} {title} {entry.get('via', '')} {' '.join(entry.get('fields', {}))}"
        if component == "condition":
            terms += " " + " ".join(entry.get("properties", []))
        if not (component == "display" and key in ("text", "bar")) and not all(
            word in terms.casefold().replace("_", " ") for word in words
        ):
            continue
        if component == "icon" and key in PROPERTY_IDS:
            item = dict(id=key, via="native", writable=True, **schema()["properties"][key])
        elif component == "icon" and key in ("width", "height"):
            item = dict(id=key, writable=True, via="size", required=["width", "height"])
        elif component == "icon" and (
            key.startswith("subborder") or key in icon_style.IconStyle.model_fields
        ):
            item = dict(id=key, **entry)
        elif component in ("condition", "subregion", "load", "display"):
            item = {"id": key, "writable": False, **entry}
        elif component == "trigger" and entry.get("via") in (
            "match_by_duration",
            "aura_filters",
            "resource",
        ):
            item = dict(id=key, **entry)
        elif component == "trigger" and key == "Cooldown Progress (Spell)":
            item = dict(
                id=key, writable=True, inputs=["source.spell"], show=["ready", "always", "cooldown"]
            )
        elif component == "trigger" and entry.get("role") == "activation":
            count = "count" in entry["supported"]
            item = dict(
                id=key,
                writable=entry["writable"],
                via="activation.filters",
                mode=entry["mode"],
                type="item_count" if count else "item_equipped",
                inputs=["item_id", "minimum" if count else "optional slot"],
                restriction=entry["reason"],
            )
            if display := entry.get("display"):
                item["display"] = {
                    "via": display["via"],
                    "input": display["input"],
                    "requires": "cooldown",
                    "filters_visibility": False,
                }
        elif component == "trigger" and entry.get("writable"):
            item = dict(
                id=key,
                writable=True,
                inputs=["source.item_id" if "itemName" in entry["supported"] else "source.slot"],
                show=["cooldown", "always"],
                restriction=entry["reason"],
            )
        else:
            item = dict(
                id=key, title=title, writable=False, reason=entry.get("reason", "Inspection only.")
            )
        if region and region != "icon":
            if component in ("icon", "subregion") or (component == "display" and key != region):
                item = dict(id=key, writable=False, reason="Unavailable on this display.")
            if component == "trigger":
                item.pop("display", None)
        matches.append(item)
        if len(json.dumps(result).encode()) > MAX_LOOKUP - 32:
            matches.pop()
            result["truncated"] = True
            break
    return result
