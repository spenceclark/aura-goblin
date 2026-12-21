"""The checked-in catalogue and Lua parser are testable without a local FA checkout."""

import hashlib
import json
from pathlib import Path

import pytest


@pytest.fixture
def builder(monkeypatch):
    monkeypatch.syspath_prepend(str(Path(__file__).parents[1] / "tools"))
    import build_catalogue

    return build_catalogue


@pytest.fixture
def catalogue(builder):
    return json.loads(builder.OUTPUT.read_bytes())


def test_provenance_and_digest(builder, catalogue):
    identifier = catalogue.pop("id")
    digest = hashlib.sha256(json.dumps(catalogue, sort_keys=True).encode()).hexdigest()
    assert identifier == f"fa-{catalogue['addon']}-catalogue-{digest[:12]}"
    assert catalogue["sources"].keys() == builder.INPUTS.keys()
    for name, (repo, expected) in builder.INPUTS.items():
        assert catalogue["commit"] == repo.split("/")[2]
        assert catalogue["sources"][name] == {
            "path": repo.split("/", 3)[3] + "/" + name + ".lua",
            "sha256": expected,
        }


def test_reject_source_drift_before_parsing(builder, tmp_path, monkeypatch):
    import pins

    monkeypatch.setattr(pins, "CACHE", tmp_path)
    (tmp_path / "Prototypes.lua").write_bytes(b"error('must never execute')")
    with pytest.raises(RuntimeError, check=lambda e: "Unexpected digest" in str(e)):
        builder.source("Prototypes", fetch=False)


def test_only_literal_fields_survive_and_callbacks_are_marked_dynamic(builder):
    root = builder.parse(b"""
        -- local example = {wrong = true}
        local example = {literal = false, ["numeric"] = -1, [variable] = true,
                         computed = getDefault(), [2] = "numeric key"}
        local function f() local example = {} end
        local prototype = {args = {
            {name = "extra", type = "collapse"},
            {name = "choice", type = "select", default = 0, required = true,
             values = function() error('cannot use at build time') end,
             test = 'do not retain'}
        }}
    """)
    tables = builder.declarations(root)
    example = tables["example"]
    assert builder.literals(example, ("literal", "numeric", "computed", "variable")) == {
        "literal": False,
        "numeric": -1,
    }
    assert builder.scalar(builder.fields(example)[2]) == "numeric key"
    [arg] = builder.arguments(tables["prototype"])
    assert arg["name"] == "choice" and arg["default"] == 0 and arg["required"]
    assert arg["dynamic"] == ["values"]
    assert "values" not in arg and "test" not in arg
    with pytest.raises(ValueError):
        builder.parse(b"local invalid = {")


def test_reviewed_mappings_and_region_defaults(catalogue):
    components = catalogue["regions"] | catalogue["subregions"]
    writable = set()
    for region, component in components.items():
        for key, setting in component["properties"].items():
            assert setting["source"] in catalogue["sources"] and setting["line"] > 0
            if setting["writable"]:
                writable.add((region, key))
            else:
                assert setting["reason"]
    assert writable == {("icon", key) for key in ("zoom", "cooldownEdge", "cooldownSwipe")}
    properties = components["icon"]["properties"]
    zoom = properties["zoom"]
    assert (zoom["minimum"], zoom["maximum"], zoom["step"], zoom["unit"]) == (
        0,
        1,
        0.01,
        "fraction",
    )
    assert properties["cooldownEdge"]["default"] is False
    assert properties["cooldownSwipe"]["default"] is True
    # Distinguish the saved size from the option's suggested value of 32.
    assert properties["width"]["default"] == 64 and "maximum" not in properties["width"]
    assert properties["alpha"]["source"] == "RegionPrototype"
    assert properties["alpha"]["default"] == 1
    assert "triggers" in properties["progressSource"]["reason"]
    assert "customcode" not in properties
    assert "glow" in components["subglow"]["properties"]


def test_trigger_metadata_is_inspectable_without_claiming_combat_support(catalogue):
    triggers = catalogue["triggers"]
    item = triggers["Cooldown Progress (Item)"]
    slot = triggers["Cooldown Progress (Equipment Slot)"]
    assert item["supported"] == ["itemName", "genericShowOn"]
    assert slot["supported"] == ["itemSlot", "genericShowOn"]
    for trigger in (item, slot):
        assert trigger["writable"] and trigger["show"] == ["showOnCooldown", "showAlways"]
        assert "Ready" in trigger["reason"]
    assert not triggers["Item Type Equipped"]["writable"]
    by_item = {arg["name"]: arg for arg in item["arguments"]}
    by_slot = {arg["name"]: arg for arg in slot["arguments"]}
    assert by_item["itemName"]["type"] == "item" and by_item["itemName"]["required"]
    assert "enable" in by_item["remaining"]["dynamic"]
    modes = catalogue["enums"][by_item["genericShowOn"]["values"]]["keys"]
    assert set(modes) == {"showAlways", "showOnReady", "showOnCooldown"}
    slots = catalogue["enums"][by_slot["itemSlot"]["values"]]["keys"]
    assert 13 in slots and 14 in slots and 20 not in slots
    assert "faAuraRemaining" in catalogue["conditions"]["durationVariables"]["keys"]
    assert any(arg["name"] == "combat" for arg in catalogue["load"])
    assert catalogue["combat"]["status"] == "requires client verification"


def test_equipment_slots_are_checked_and_labelled():
    from aura_goblin.catalogue import equipment_slots, slot_label
    from aura_goblin.serialization import AuraError

    assert equipment_slots() == (1, 2, 3, *range(5, 20))
    assert slot_label(13) == "Upper trinket (slot 13)"
    assert slot_label(14) == "Lower trinket (slot 14)"
    assert slot_label(18) == "Ranged (slot 18)"
    for slot in (4, 20, 0, 1.0, True, "13"):
        with pytest.raises(AuraError):
            slot_label(slot)


def test_reject_changes_to_slot_and_cooldown_contracts(builder, catalogue):
    triggers = catalogue["triggers"]
    enums = catalogue["enums"]

    def types(slots):
        entries = ", ".join(f"[{index}] = {symbol}" for index, (symbol, _) in slots.items())
        return builder.declarations(
            builder.parse(f"Private.item_slot_types = {{{entries}}}".encode())
        )

    builder.review_cooldowns(triggers, enums, types(builder.SLOTS))
    for changed in (
        builder.SLOTS | {20: ("EXTRASLOT", "Extra")},
        builder.SLOTS | {13: builder.SLOTS[14]},
    ):
        with pytest.raises(ValueError):
            builder.review_cooldowns(triggers, enums, types(changed))

    modes = enums["cooldown_progress_behavior_types"]["keys"]
    modes.append("unexpectedMode")
    with pytest.raises(ValueError):
        builder.review_cooldowns(triggers, enums, types(builder.SLOTS))
    modes.pop()
    args = triggers["Cooldown Progress (Equipment Slot)"]["arguments"]
    next(arg for arg in args if arg["name"] == "itemSlot")["values"] = "other_slots"
    with pytest.raises(ValueError):
        builder.review_cooldowns(triggers, enums, types(builder.SLOTS))


def test_native_filter_review_requires_exact_item_matches_and_scalar_count(builder, catalogue):
    triggers = catalogue["triggers"]
    enums = catalogue["enums"]
    builder.review_activation(triggers, enums)
    assert triggers["Item Count"]["operator"] == ">="
    for event, field in (("Item Count", "count"), ("Item Equipped", "itemSlot")):
        trigger = triggers[event]
        assert trigger["writable"] and trigger["role"] == "activation"
        assert trigger["mode"] == "all" and trigger["supported"] == ["itemName", field]

    item = next(a for a in triggers["Item Equipped"]["arguments"] if a["name"] == "itemName")
    item["only_exact"] = False
    with pytest.raises(ValueError):
        builder.review_activation(triggers, enums)
    item["only_exact"] = True

    count = next(a for a in triggers["Item Count"]["arguments"] if a["name"] == "count")
    count["dynamic"] = ["multiEntry"]
    with pytest.raises(ValueError):
        builder.review_activation(triggers, enums)
    del count["dynamic"]
    enums["operator_types"]["keys"].remove(">=")
    with pytest.raises(ValueError):
        builder.review_activation(triggers, enums)


def test_inventory_count_mapping_requires_a_numeric_stored_stack(builder, catalogue):
    display = catalogue["triggers"]["Item Count"]["display"]
    text = catalogue["subregions"][display["subregion"]]["properties"][display["property"]]
    assert text["writable"] is False
    assert text["via"] == display["via"] == "inventory_count"
    assert text["state"] == display["state"] == "stacks"
    assert display["input"] == "item_id"
    invalid = builder.parse(b"""
        Private.event_prototypes = {
            ["Item Count"] = {args = {
                {name = "stacks", init = "count", store = false, conditionType = "number"}
            }}
        }
    """)
    with pytest.raises(ValueError):
        builder.review_inventory_count(catalogue, builder.declarations(invalid))


def test_only_reviewed_optional_load_filters_are_writable(builder, catalogue):
    reviewed = {arg["name"]: arg for arg in catalogue["load"] if arg.get("writable")}
    selector = reviewed.pop("class_and_spec")
    assert selector["key"] == "class" and selector["field"] == "use_class_and_spec"
    assert selector["values"] == "spec_types_all"
    assert set(reviewed) == {"combat", "alive", "mounted"}
    for key, entry in reviewed.items():
        assert entry["type"] == "tristate" and entry["field"] == "use_" + key
        assert entry["source"] == "Prototypes" and entry["line"] > 0
    assert reviewed["combat"]["events"] == ["PLAYER_REGEN_DISABLED", "PLAYER_REGEN_ENABLED"]
    assert reviewed["alive"]["events"] == ["PLAYER_DEAD", "PLAYER_ALIVE", "PLAYER_UNGHOST"]
    assert reviewed["mounted"]["events"] == ["PLAYER_MOUNT_DISPLAY_CHANGED"]

    source = ", ".join(
        f'{{name="{key}", display=L["{entry["label"].title()}"], type="tristate", '
        'init="arg", optional=true, events={"TEST"}}'
        for key, entry in reviewed.items()
    )

    def load(text):
        root = builder.parse(("local prototype = {args={" + text + "}}").encode())
        return builder.review_load(builder.declarations(root)["prototype"])

    source += (
        ', {name="class_and_spec", display=L["Player Class"], type="multiselect", '
        'values="spec_types_all", init="arg", enable=true, hidden=false, events={"PLAYER_TALENT_UPDATE"}}'
    )
    assert len(load(source)) == 4
    for old, new in (
        ("spec_types_all", "class_types"),
        ("enable=true", "enable=false"),
        ("hidden=false", "hidden=true"),
    ):
        with pytest.raises(ValueError):
            load(source.replace(old, new))
    for changed in (
        "optional=false",
        "optional=true, test='override'",
        "optional=true, hidden=true",
    ):
        with pytest.raises(ValueError):
            load(source.replace("optional=true", changed, 1))
    with pytest.raises(ValueError):
        load(source + ", " + source)


def test_bar_and_text_choices_match_their_native_output(catalogue):
    from aura_goblin.cooldowns import Item, item_icon
    from aura_goblin.document import inspect
    from aura_goblin.regions import Bar, Text, build, display_of

    source = inspect(item_icon(Item(type="item", item_id=13446))).original["d"]
    for key, model, kind in (("aurabar", Bar, "bar"), ("text", Text, "text")):
        region = catalogue["regions"][key]
        metadata = region["builder"]
        assert metadata["type"] == kind and metadata["via"] == "display"
        assert set(metadata["sources"]) == {"aura", "cooldown"}
        row = build(source, model(type=kind))
        defaults = display_of(row).model_dump()
        for field, rule in metadata["fields"].items():
            assert defaults[field] == rule["default"]
            prop = rule["property"]
            assert prop in region["properties"] and prop in row
            for choice, expected in rule.get("values", {}).items():
                display = model.model_validate({"type": kind, field: choice})
                assert build(source, display)[prop] == expected

    text = catalogue["regions"]["text"]
    assert text["properties"]["fontSize"]["default"] == 12
    assert text["builder"]["fields"]["font_size"]["default"] == 18
    assert text["builder"]["fields"]["format"]["values"] == {"remaining": "%p", "name": "%n"}
    assert catalogue["regions"]["aurabar"]["properties"]["barColor"]["default"] == [1, 0, 0, 1]
