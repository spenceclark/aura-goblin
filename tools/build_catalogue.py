"""Generate inspectable FA metadata offline. Only reviewed mappings permit writes."""

import argparse
import hashlib
import json

import tree_sitter_lua
from lupa.lua51 import LuaRuntime
from pins import ADDON, CATALOGUE, ROOT, SOURCES, source
from tree_sitter import Language, Node, Parser

OUTPUT = ROOT / "src/aura_goblin/packs/fa-catalogue.json"
INPUTS = CATALOGUE | {
    name: SOURCES[name]
    for name in (
        "Icon",
        "Text",
        "SubText",
        "SecretAuraAppearance",
        "SecretAuraConditions",
        "RegionPrototype",
        "GenericTrigger",
        "ForeverAuras",
    )
}
# These properties share a validated direct mapping from the property to the saved icon.
# Check both the default and the option type when updating the source pins.
ICON_WRITES = {
    "zoom": ("Zoom", "number", 0),
    "cooldownEdge": ("Cooldown edge", "boolean", False),
    "cooldownSwipe": ("Cooldown swipe", "boolean", True),
}
# The labels in Types.lua are references to localized client globals. Keep
# reviewed English labels alongside those globals so swapping two IDs fails CI.
SLOTS = {
    1: ("HEADSLOT", "Head"),
    2: ("NECKSLOT", "Neck"),
    3: ("SHOULDERSLOT", "Shoulders"),
    5: ("CHESTSLOT", "Chest"),
    6: ("WAISTSLOT", "Waist"),
    7: ("LEGSSLOT", "Legs"),
    8: ("FEETSLOT", "Feet"),
    9: ("WRISTSLOT", "Wrist"),
    10: ("HANDSSLOT", "Hands"),
    11: ("FINGER0SLOT_UNIQUE", "Upper ring"),
    12: ("FINGER1SLOT_UNIQUE", "Lower ring"),
    13: ("TRINKET0SLOT_UNIQUE", "Upper trinket"),
    14: ("TRINKET1SLOT_UNIQUE", "Lower trinket"),
    15: ("BACKSLOT", "Back"),
    16: ("MAINHANDSLOT", "Main hand"),
    17: ("SECONDARYHANDSLOT", "Off hand"),
    18: ("RANGEDSLOT", "Ranged"),
    19: ("TABARDSLOT", "Tabard"),
}


def parse(data: bytes) -> Node:
    root = Parser(Language(tree_sitter_lua.language())).parse(data).root_node
    if root.has_error:
        raise ValueError("Unrecognised Lua syntax. Review the source before updating the pack.")
    return root


def declarations(root: Node) -> dict[str, Node]:
    """Only direct assignments. Never treat an assignment in a function as unconditional."""
    result = {}
    for statement in root.named_children:
        if statement.type == "variable_declaration":
            statement = statement.named_children[0]
        if statement.type != "assignment_statement":
            continue
        names, values = (node for node in statement.named_children if node.type != "comment")
        if names.named_child_count == values.named_child_count == 1:
            result[names.text.decode()] = values.named_children[0]
    return result


def scalar(node: Node | None):
    """Unresolved expressions stay absent. Never use the source text as a fallback."""
    if node is None:
        return None
    match node.type:
        case "true" | "false":
            return node.type == "true"
        case "string":
            text = node.text.decode()
            if text[0] in ("'", '"') and "\\" not in text:
                return text[1:-1]
        case "number":
            return float(node.text) if b"." in node.text else int(node.text, 0)
        case "unary_expression" if node.text.startswith(b"-"):
            operand = node.child_by_field_name("operand")
            if operand.type == "number":
                return -scalar(operand)
    return None


def fields(table: Node | None) -> dict:
    result = {}
    if table is None or table.type != "table_constructor":
        return result
    for field in table.named_children:
        name = field.child_by_field_name("name")
        if name is None:
            continue
        # [variable] is computed, while variable on its own is a literal field name.
        key = name.text.decode() if field.children[0].type == "identifier" else scalar(name)
        if key is not None:
            result[key] = field.child_by_field_name("value")
    return result


def literals(table: Node | None, keys: tuple[str, ...]) -> dict:
    items = fields(table)
    return {key: value for key in keys if (value := scalar(items.get(key))) is not None}


def evidence(name: str, node: Node) -> dict:
    return {"source": name, "line": node.start_point.row + 1}


def inherited(root: Node, region: Node, defaults: dict) -> dict:
    """Run only pinned registration helpers, never an aura or a supplied property value.

    Screen dimensions are soft UI hints only and aren't exported as bounds.
    """
    prefix = b"Private.regionPrototype."
    helpers = {
        prefix + name
        for name in (b"AddAlphaToDefault", b"AddProgressSourceToDefault", b"AddProperties")
    }
    functions = {
        node.child_by_field_name("name").text: node
        for node in root.named_children
        if node.type == "function_declaration" and node.child_by_field_name("name").text in helpers
    }
    lua = LuaRuntime(register_eval=False, register_builtins=False, max_memory=1024 * 1024)
    # Execute with an empty global environment. No game, Python, OS or library access.
    load = lua.eval("function(s) return setfenv(assert(loadstring(s)), {})() end")
    setup = b"""
    local Private = {regionPrototype={}}
    local WeakAuras, L = {}, {Alpha="Alpha"}
    local screenWidth, screenHeight = 1920, 1080
    """
    api = load(
        setup + b"\n".join(n.text for n in functions.values()) + b"\nreturn Private.regionPrototype"
    )
    stored = lua.table_from(defaults)
    properties = lua.table()
    for call in region.named_children:
        if call.type != "function_call":
            continue
        function = call.child_by_field_name("name").text
        if function not in helpers:
            continue
        method = function.removeprefix(prefix).decode()
        if method == "AddProperties":
            api[method](properties, stored)
        else:
            api[method](stored)
    defaults["alpha"] = stored.alpha
    return {
        key: (
            evidence("RegionPrototype", functions[prefix + b"AddProperties"]),
            {k: v for k, v in value.items() if k in ("type", "min", "max", "isPercent")},
        )
        for key, value in properties.items()
        if key != "customcode"
    }


def region(name: str, root: Node, prototype: Node) -> dict:
    tables = declarations(root)
    defaults = {key: scalar(node) for key, node in fields(tables["default"]).items()}
    properties = {
        key: (evidence(name, node), literals(node, ("type", "min", "max", "step", "isPercent")))
        for key, node in fields(tables["properties"]).items()
    }
    if name in ("Icon", "AuraBar", "Text"):
        properties.update(inherited(prototype, root, defaults))
    result = {}
    for key, (location, facts) in properties.items():
        kind = facts.get("type", "unresolved")
        prop = location | {"type": "boolean" if kind == "bool" else kind, "writable": False}
        if defaults.get(key) is not None:
            prop["default"] = defaults[key]
        for field, target in (("min", "minimum"), ("max", "maximum"), ("step", "step")):
            if field in facts:
                prop[target] = facts[field]
        if facts.get("isPercent"):
            prop["unit"] = "fraction"
        if key in ("iconSource", "progressSource"):
            prop["reason"] = "Available choices depend on the display's configured triggers."
        elif key in ("inverse", "desaturate"):
            prop["reason"] = "Existing display behaviour may control this setting."
        else:
            prop["reason"] = "No reviewed direct mapping for this property."
        result[key] = prop
    if name == "Icon":
        for key, (label, kind, default) in ICON_WRITES.items():
            prop = result[key]
            if (
                prop["type"] != kind
                or type(prop["default"]) is not type(default)
                or prop["default"] != default
            ):
                raise ValueError(f"Review the icon mapping for {key}.")
            del prop["reason"]
            prop.update(writable=True, label=label)
    return {"properties": result}


def arguments(prototype: Node) -> list[dict]:
    args = fields(prototype).get("args")
    if args is None or args.type != "table_constructor":
        return []
    result = []
    for entry in args.named_children:
        node = entry.child_by_field_name("value")
        facts = literals(
            node,
            (
                "name",
                "type",
                "values",
                "default",
                "required",
                "hidden",
                "conditionType",
                "conditionValues",
                "operator_types",
                "enable",
                "showExactOption",
                "only_exact",
                "multiEntry",
            ),
        )
        if "name" not in facts or facts.get("type") in ("description", "collapse"):
            continue
        if "type" not in facts and "conditionType" not in facts:
            continue
        dynamic = sorted(
            {"enable", "values", "required", "hidden", "default", "multiEntry"}
            & (fields(node).keys() - facts.keys())
        )
        if dynamic:
            facts["dynamic"] = dynamic
        result.append(evidence("Prototypes", node) | facts)
    return result


def review_cooldowns(triggers: dict, enums: dict, types: dict[str, Node]) -> None:
    slots = fields(types["Private.item_slot_types"])
    if list(slots) != list(SLOTS) or any(type(key) is not int for key in slots):
        raise ValueError("Review equipment slot identifiers.")
    for slot, value in slots.items():
        # Forever retains the ranged slot despite its localized label being optional.
        if slot == 18 and value.type == "binary_expression":
            value = value.child_by_field_name("left")
        if value.type != "identifier" or value.text.decode() != SLOTS[slot][0]:
            raise ValueError(f"Review the client label for slot {slot}.")
    enums["item_slot_types"]["labels"] = {str(key): SLOTS[key][1] for key in slots}
    choice = "cooldown_progress_behavior_types"
    if set(enums[choice]["keys"]) != {"showOnCooldown", "showAlways", "showOnReady"}:
        raise ValueError("Review cooldown visibility modes.")
    for timer in ("Spell", "Item", "Equipment Slot"):
        args = triggers[f"Cooldown Progress ({timer})"]["arguments"]
        if not any(
            arg["name"] == "onCooldown" and arg.get("conditionType") == "bool" for arg in args
        ):
            raise ValueError(f"Review On Cooldown for {timer}.")
    for event, identifier, expected in (
        ("Cooldown Progress (Item)", "itemName", {"type": "item"}),
        (
            "Cooldown Progress (Equipment Slot)",
            "itemSlot",
            {"type": "select", "values": "item_slot_types"},
        ),
    ):
        entry = triggers[event]
        required = [arg for arg in entry["arguments"] if arg.get("required")]
        show = {"type": "select", "values": choice, "default": "showOnCooldown"}
        if (
            entry.get("type") != "item"
            or entry.get("progressType") != "timed"
            or [arg["name"] for arg in required] != [identifier, "genericShowOn"]
            or not expected.items() <= required[0].items()
            or not show.items() <= required[1].items()
            or any(arg.get("dynamic") or arg.get("hidden") for arg in required)
        ):
            raise ValueError(f"Review required fields for {event}.")
        entry.update(
            writable=True,
            supported=[identifier, "genericShowOn"],
            show=["showOnCooldown", "showAlways"],
            reason="Ready requires separate availability checks. Verify combat behaviour in game.",
        )


def review_activation(triggers: dict, enums: dict) -> None:
    """Restrict composition to exact item filters with a separate primary timer."""
    if ">=" not in enums["operator_types"]["keys"]:
        raise ValueError("Review the minimum count operator.")
    for event, progress, exact, key, expected, reason in (
        (
            "Item Count",
            "static",
            "showExactOption",
            "count",
            {"type": "number"},
            "Exact item ID and minimum count. Excludes bank and charges.",
        ),
        (
            "Item Equipped",
            "none",
            "only_exact",
            "itemSlot",
            {"type": "select", "values": "item_slot_types"},
            "Exact item ID equipped in any slot or one chosen slot.",
        ),
    ):
        entry = triggers[event]
        required = [arg["name"] for arg in entry["arguments"] if arg.get("required")]
        (item,) = [arg for arg in entry["arguments"] if arg["name"] == "itemName"]
        (selector,) = [arg for arg in entry["arguments"] if arg["name"] == key]
        if (
            entry["type"] != "item"
            or entry["progressType"] != progress
            or required != ["itemName"]
            or item["type"] != "item"
            or item.get(exact) is not True
            or not expected.items() <= selector.items()
            or any(
                arg.get("dynamic")
                or arg.get("hidden")
                or arg.get("multiEntry")
                or arg.get("enable") is False
                for arg in (item, selector)
            )
        ):
            raise ValueError(f"Review the native filter for {event}.")
        entry.update(
            writable=True,
            role="activation",
            mode="all",
            supported=["itemName", key],
            reason=reason,
        )
    triggers["Item Count"]["operator"] = ">="


def review_load(prototype: Node) -> list[dict]:
    """Check the native class selector and optional player-state switches."""
    entries = arguments(prototype)
    labels = {"combat": "In combat", "alive": "Alive", "mounted": "Mounted"}
    by_name = {entry["name"]: entry for entry in entries}
    for field in fields(prototype)["args"].named_children:
        arg = field.child_by_field_name("value")
        options = fields(arg)
        name = scalar(options.get("name"))
        if name == "class_and_spec":
            if name not in by_name or not {"display", "events"} <= options.keys():
                raise ValueError("Missing metadata for Player Class.")
            entry = by_name[name]
            if (
                entry.get("writable")
                or entry.get("type") != "multiselect"
                or entry.get("values") != "spec_types_all"
                or entry.get("enable") is not True
                or entry.get("hidden") is not False
                or scalar(options.get("init")) != "arg"
                or scalar(options["display"].child_by_field_name("field")) != "Player Class"
                or [
                    scalar(v.child_by_field_name("value")) for v in options["events"].named_children
                ]
                != ["PLAYER_TALENT_UPDATE"]
                or options.keys()
                - {
                    "name",
                    "display",
                    "type",
                    "values",
                    "init",
                    "enable",
                    "hidden",
                    "events",
                    "sorted",
                    "sortOrder",
                }
            ):
                raise ValueError("Review the Player Class load selector.")
            entry.update(
                writable=True, key="class", field="use_class_and_spec", label="Player Class"
            )
            continue
        if name not in labels:
            continue
        if "events" not in options or "display" not in options or name not in by_name:
            raise ValueError(f"Missing metadata for load filter {name}.")
        events = [
            scalar(value.child_by_field_name("value")) for value in options["events"].named_children
        ]
        display = options["display"].child_by_field_name("field")
        if (
            by_name[name].get("writable")
            or scalar(options.get("type")) != "tristate"
            or scalar(options.get("optional")) is not True
            or scalar(options.get("init")) != "arg"
            or scalar(display) != labels[name].title()
            or options.keys() - {"name", "display", "type", "init", "optional", "events", "width"}
            or not events
            or not all(isinstance(event, str) for event in events)
        ):
            raise ValueError(f"Review the optional load filter for {name}.")
        by_name[name].update(writable=True, field=f"use_{name}", label=labels[name], events=events)
    if {arg["name"] for arg in entries if arg.get("writable")} != labels.keys() | {
        "class_and_spec"
    }:
        raise ValueError("Missing a reviewed load filter.")
    return entries


def trigger_catalogue(prototypes: dict[str, Node], types: dict[str, Node]) -> dict:
    load = review_load(prototypes["Private.load_prototype"])
    triggers = {}
    for key, node in fields(prototypes["Private.event_prototypes"]).items():
        args = arguments(node)
        triggers[key] = (
            evidence("Prototypes", node)
            | literals(node, ("type", "progressType"))
            | {
                "arguments": args,
                "writable": False,
                "reason": "Trigger declaration requires a validated adapter."
                if args
                else "Dynamic or external trigger definition.",
            }
        )
    # String operators include Lua pattern expressions. Keep only numeric/equality metadata.
    referenced = {"operator_types", "equality_operator_types", "operator_types_without_equal"}
    for entries in [load, *(trigger["arguments"] for trigger in triggers.values())]:
        for item in entries:
            for field in ("values", "conditionValues", "operator_types"):
                if isinstance(item.get(field), str):
                    referenced.add(item[field])
    enums = {}
    for name in sorted(referenced):
        node = types.get("Private." + name)
        if keys := list(fields(node)):
            enums[name] = evidence("Types", node) | {"keys": keys}
    review_cooldowns(triggers, enums, types)
    review_activation(triggers, enums)
    return {
        "triggers": triggers,
        "load": load,
        "enums": enums,
        "unresolvedEnums": sorted(referenced - enums.keys()),
    }


def conditions(root: Node) -> dict:
    tables = declarations(root)
    result = {}
    for name in (
        "nativeVariables",
        "durationVariables",
        "rootProperties",
        "elementProperties",
        "Display.missingRootProperties",
    ):
        node = tables[name]
        members = fields(node)
        if name.endswith("Properties"):
            keys = {key: list(fields(table)) for key, table in members.items()}
        else:
            keys = list(members)
        result[name] = evidence("SecretAuraConditions", node) | {"keys": keys}
    return result


def review_inventory_count(data: dict, prototypes: dict[str, Node]) -> None:
    """Only the pinned Item Count state's stacks can feed the read-only stock label."""
    count = fields(prototypes["Private.event_prototypes"])["Item Count"]
    args = fields(count)["args"]
    (stacks,) = [
        arg
        for field in args.named_children
        if (arg := field.child_by_field_name("value")) is not None
        and scalar(fields(arg).get("name")) == "stacks"
    ]
    properties = data["subregions"]["subtext"]["properties"]
    text = properties["text_text"]
    if (
        literals(stacks, ("init", "store", "conditionType"))
        != {"init": "count", "store": True, "conditionType": "number"}
        or text["type"] != "string"
        or properties["text_visible"]["type"] != "boolean"
    ):
        raise ValueError("Review the inventory count display mapping.")
    data["triggers"]["Item Count"]["display"] = evidence("Prototypes", stacks) | {
        "via": "inventory_count",
        "input": "item_id",
        "subregion": "subtext",
        "property": "text_text",
        "state": "stacks",
    }
    text.update(
        via="inventory_count",
        trigger="Item Count",
        state="stacks",
        reason="Only the inventory count label is supported through this mapping.",
    )


def review_displays(data: dict, roots: dict[str, Node], prototypes: dict[str, Node]) -> None:
    """Keep the restricted bar and text adapters separate from raw FA properties."""
    bar = data["regions"]["aurabar"]
    text = data["regions"]["text"]
    props = bar["properties"]
    font = text["properties"]["fontSize"]
    options = declarations(roots["DefaultOptions"])
    orientations = declarations(roots["Types"])["Private.orientation_types"]
    choices = {key.lower(): key for key in fields(orientations)}
    tokens = {"remaining": "%p", "name": "%n"}
    symbols = fields(prototypes["Private.dynamic_texts"])
    if (
        props["orientation"]["default"] != "HORIZONTAL"
        or set(choices) != {"horizontal", "vertical", "horizontal_inverse", "vertical_inverse"}
        or props["inverse"]["default"] is not False
        or props["width"]["default"] != 200
        or props["height"]["default"] != 15
        or scalar(options["WeakAuras.defaultFont"]) != "Friz Quadrata TT"
        or scalar(options["WeakAuras.defaultFontSize"]) != 12
        or font["minimum"] != 6
        or font["step"] != 1
        or text["properties"]["displayText"]["default"] != "%p"
        or not all("get" in fields(symbols[token[1:]]) for token in tokens.values())
    ):
        raise ValueError("Review native bar and text mappings.")
    font.update(default=12, defaultSource="DefaultOptions")
    for region, name, key, expected in (
        (bar, "AuraBar", "barColor", [1, 0, 0, 1]),
        (text, "Text", "color", [1, 1, 1, 1]),
    ):
        default = fields(declarations(roots[name])["default"])[key]
        channels = [scalar(value.child_by_field_name("value")) for value in default.named_children]
        if channels != expected or region["properties"][key]["type"] != "color":
            raise ValueError(f"Review {name} colour mapping.")
        region["properties"][key]["default"] = channels
    bar["builder"] = {
        "via": "display",
        "type": "bar",
        "label": "Progress bar",
        "sources": ["aura", "cooldown"],
        "fields": {
            "direction": evidence("Types", orientations)
            | {"property": "orientation", "values": choices, "default": "horizontal"},
            "progress": {
                "property": "inverse",
                "values": {"elapsed": True, "remaining": False},
                "default": "remaining",
            },
            "color": {"property": "barColor", "default": "#FF0000"},
        },
    }
    text["builder"] = {
        "via": "display",
        "type": "text",
        "label": "Standalone text",
        "sources": ["aura", "cooldown"],
        "fields": {
            "format": evidence("Prototypes", prototypes["Private.dynamic_texts"])
            | {"property": "displayText", "values": tokens, "default": "remaining"},
            # The upper bound and size 18 are editor choices. FA's 72 is a soft maximum.
            "font_size": {
                "property": "fontSize",
                "minimum": font["minimum"],
                "maximum": 80,
                "default": 18,
            },
            "color": {"property": "color", "default": "#FFFFFF"},
        },
    }


def generate(fetch: bool) -> str:
    roots = {name: parse(source(name, fetch)) for name in INPUTS}
    prototypes = declarations(roots["Prototypes"])
    warnings = next(
        node
        for node in roots["TriggerSecretWarnings"].named_children
        if node.type == "function_declaration"
        and node.child_by_field_name("name").text == b"Warnings.GetScope"
    )
    data = {
        "commit": ADDON.split("/")[2],
        "addon": "1.4.73",
        "schema": 94,
        "sources": {
            name: {"path": repo.split("/", 3)[3] + "/" + name + ".lua", "sha256": digest}
            for name, (repo, digest) in INPUTS.items()
        },
        "regions": {
            name.lower(): region(name, roots[name], roots["RegionPrototype"])
            for name in ("Icon", "Text", "AuraBar")
        },
        "subregions": {
            key: region(name, roots[name], roots["RegionPrototype"])
            for key, name in (("subtext", "SubText"), ("subglow", "Glow"))
        },
        "conditions": conditions(roots["SecretAuraConditions"]),
        "combat": evidence("TriggerSecretWarnings", warnings)
        | {"status": "requires client verification"},
        **trigger_catalogue(prototypes, declarations(roots["Types"])),
    }
    review_inventory_count(data, prototypes)
    review_displays(data, roots, prototypes)
    digest = hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()
    data["id"] = f"fa-{data['addon']}-catalogue-{digest[:12]}"
    return json.dumps(data, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rendered = generate(args.fetch)
    if args.check:
        if OUTPUT.read_text(encoding="utf-8") != rendered:
            raise SystemExit("Catalogue drift. Regenerate and review the capability changes.")
    else:
        OUTPUT.write_text(rendered, encoding="utf-8", newline="\n")
    print(json.loads(rendered)["id"])
