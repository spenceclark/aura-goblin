"""Run FA's trigger and load compilers on fixed, synthetic display settings only."""

from itertools import product
from typing import Any

from build_catalogue import declarations, parse
from lupa.lua51 import LuaRuntime
from pins import source
from tree_sitter import Node

from aura_goblin.class_load import STARTER_SPEC, native
from aura_goblin.cooldowns import Activation, Item, ItemCount, ItemEquipped, item_icon
from aura_goblin.editing import Proposal, SetLoad, as_table, verify_reexport
from aura_goblin.history import History
from aura_goblin.serialization import equal


def _function(root: Node, name: str) -> bytes:
    return next(
        node.text
        for node in root.named_children
        if node.type == "function_declaration"
        and node.child_by_field_name("name").text == name.encode()
    )


def verify_load(harness: Any, core: Node, declaration: Node) -> None:
    """Check every combination of three optional load switches and all player states."""
    # Isolate the load predicate from talent controls and untranslated labels.
    lua = LuaRuntime(register_eval=False, register_builtins=False, max_memory=2 * 1024 * 1024)
    execute = lua.eval(b"""
        (function()
          local env = {
            table=table, string=string, pairs=pairs, ipairs=ipairs, type=type,
            tinsert=table.insert, tostring=tostring, tonumber=tonumber,
            L=setmetatable({}, {__index=function(_,k) return k end}),
            constants={}, WeakAuras={newFeatureString=""},
            Private={checkForSingleLoadCondition=function() end}
          }
          return function(s) return setfenv(assert(loadstring(s)),env)() end
        end)()
    """)
    prototype = execute(b"return " + declaration.text)
    routines = [
        _function(core, name) for name in ("EvalBooleanArg", "singleTest", "ConstructFunction")
    ]
    build = execute(b"\n".join(routines) + b"\nreturn ConstructFunction")
    events = {
        "combat": {"PLAYER_REGEN_DISABLED", "PLAYER_REGEN_ENABLED"},
        "alive": {"PLAYER_DEAD", "PLAYER_ALIVE", "PLAYER_UNGHOST"},
        "mounted": {"PLAYER_MOUNT_DISPLAY_CHANGED"},
    }
    initial = History.start(item_icon(Item(type="item", item_id=13446)))
    all_on = SetLoad(op="set_load", load=dict.fromkeys(events, True))
    enabled = initial.apply(Proposal(base_revision=0, operations=(all_on,)))
    for token, number in STARTER_SPEC.items():
        update = SetLoad.model_validate({"op": "set_load", "load": {"class": token, "alive": True}})
        edited = initial.apply(Proposal(base_revision=0, operations=(update,))).current
        saved = History.start(harness.check_import(edited.paste)).current
        verify_reexport(edited, saved)
        synthetic = {**native(token), "use_alive": True}
        if not equal(as_table(saved.original["d"])["load"], synthetic):
            raise RuntimeError("Player Class changed during import.")
        # Compile only synthetic constants. The client supplies the starter spec after
        # addonRestrictionsActive in ScanForLoads_Auras.
        code, listeners, _ = build(prototype, lua.table_from(synthetic, recursive=True), False)
        if "PLAYER_TALENT_UPDATE" not in listeners:
            raise RuntimeError("Missing Player Class listener.")
        predicate = execute(code)
        for actual, alive in product(STARTER_SPEC.values(), (True, False)):
            args = ("ScanForLoads_Auras", False, alive, *([False] * 8), actual)
            if predicate(*args) != (alive and actual == number):
                raise RuntimeError(f"Player Class mismatch for {token} with spec {actual}.")
    for selected in product((None, True, False), repeat=3):
        choices = dict(zip(events, selected, strict=True))
        edits = {k: v if v is not None else "clear" for k, v in choices.items()}
        if edits == all_on.load:
            edited = enabled.current
        else:
            update = SetLoad(op="set_load", load=edits)
            edited = enabled.apply(Proposal(base_revision=1, operations=(update,))).current
        saved = History.start(harness.check_import(edited.paste)).current
        verify_reexport(edited, saved)
        expected = {"use_" + k: v for k, v in choices.items() if v is not None}
        if not equal(as_table(saved.original["d"])["load"], expected):
            raise RuntimeError("Native load settings changed after import.")
        # Never compile an imported load object. Only bools from product() enter FA.
        constants = lua.table_from(expected)
        code, listeners, _ = build(prototype, constants, False)
        required = {event for k, v in choices.items() if v is not None for event in events[k]}
        if set(listeners.keys()) != required:
            raise RuntimeError("Unexpected player-state listeners for the native load filters.")
        test = execute(code)
        options = execute(build(prototype, constants, True)[0])
        for states in product((True, False), repeat=3):
            combat, alive, mounted = states
            # Mirror ScanForLoads_Auras through the mounted parameter. The
            # intervening encounter, war mode, pet and vehicle inputs are off.
            args = (
                "ScanForLoads_Auras",
                combat,
                alive,
                False,
                False,
                False,
                False,
                False,
                False,
                mounted,
            )
            active = all(
                want is None or want == got for want, got in zip(selected, states, strict=True)
            )
            if test(*args) != active or not options(*args):
                raise RuntimeError("Unexpected native load or options result.")


def verify_activation(harness: Any, core: Node, events: dict, fetch: bool) -> None:
    generic = parse(source("GenericTrigger", fetch))
    routines = [
        _function(generic, name)
        for name in ("TestForToggle", "singleTest", "ConstructTest", "ConstructFunction")
    ]
    routines.extend(
        _function(core, name)
        for name in (
            "evaluateTriggerStateTriggers",
            "ReplaceValuePlaceHolders",
            "nextState",
            "HiddenText",
            "FormatStateValue",
            "ValueForSymbol",
            "Private.ReplacePlaceHolders",
        )
    )
    # No game libraries, OS, Python or filesystem in the environment used by
    # the pinned routines. The fake bag has only item 13446, and the trinket
    # is either absent or in one of the player's two trinket slots.
    lua = LuaRuntime(register_eval=False, register_builtins=False, max_memory=2 * 1024 * 1024)
    execute = lua.eval(b"""
        (function()
          local env = {
            table=table, string=string, pairs=pairs, ipairs=ipairs, type=type, tostring=tostring,
            tonumber=tonumber, tinsert=table.insert, tconcat=table.concat, L={ItemId="", ["Item Slot"]=""},
            WeakAuras={newFeatureString="", IsOptionsOpen=function() return false end},
            Item={}, C_TradeSkillUI={GetItemReagentQualityByItemInfo=function() end},
            triggerState={}, Private={dynamic_texts={}},
            hasanysecretvalues=function(a,b) return a=="secret" or b=="secret" end,
          }
          env.issecretvalue=function(value) return value == "secret" end
          env.C_Item={
            GetItemInfo=function() return "Name" end,
            GetItemInfoInstant=function(id) return id end,
            GetItemCount=function(id, bank, charges, _, warbank)
              assert(id==13446 and not bank and not charges and not warbank)
              return env.count
            end,
            GetItemIconByID=function() end, GetItemNameByID=function() end,
            IsEquippedItem=function(id) return id==20130 and env.equipped~=0 end
          }
          env.Item.CreateFromEquipmentSlot=function(_,slot)
            return {
              IsItemEmpty=function() return env.equipped==0 end,
              GetItemID=function() return slot==env.equipped and 20130 or 18820 end
            }
          end
          return function(s) return setfenv(assert(loadstring(s)),env)() end
        end)()
    """)
    check_equipped = declarations(generic)["WeakAuras.CheckForItemEquipped"]
    build = execute(
        b"\n".join(routines)
        + b"\nWeakAuras.CheckForItemEquipped = "
        + check_equipped.text
        + b"\ncombine = evaluateTriggerStateTriggers\nreturn ConstructFunction"
    )
    evaluate = execute(b"""
        return function(mode, primary, testCount, testGear, n, slot)
          count, equipped = n, slot
          local active = (primary and 1 or 0)
          if testCount({}, "BAG_UPDATE_DELAYED") then active = active + 1 end
          if testGear({}, "PLAYER_EQUIPMENT_CHANGED") then active = active + 1 end
          triggerState.test = {disjunctive=mode, triggerCount=active, numTriggers=3}
          return combine("test")
        end
    """)
    for slot in (None, 13):
        activation = Activation(
            filters=(
                ItemCount(type="item_count", item_id=13446, minimum=2),
                ItemEquipped(type="item_equipped", item_id=20130, slot=slot),
            )
        )
        icon = item_icon(Item(type="item", item_id=13446), "cooldown", activation)
        original = History.start(icon).current
        saved = History.start(harness.check_import(icon)).current
        verify_reexport(original, saved)
        triggers = as_table(as_table(saved.original["d"])["triggers"])
        if triggers["activeTriggerMode"] != 1 or triggers["disjunctive"] != "all":
            raise RuntimeError("A filter replaced the primary timer or changed the combination.")
        count = dict(
            type="item",
            event="Item Count",
            itemName=13446,
            use_itemName=True,
            use_exact_itemName=True,
            use_count=True,
            count=2,
            count_operator=">=",
        )
        gear = dict(type="item", event="Item Equipped", itemName=20130, use_itemName=True)
        if slot:
            gear.update(use_itemSlot=True, itemSlot=slot)
        checks = []
        for index, expected in enumerate((count, gear), 2):
            if not equal(as_table(triggers[index])["trigger"], expected):
                raise RuntimeError("Expected a known synthetic filter after re-export.")
            prototype = execute(b"return " + events[expected["event"]].text)
            # Only the constants above reach the Lua compiler. The exported
            # trigger is compared as data, never passed to an evaluator.
            checks.append(execute(build(prototype, lua.table_from(expected))))
        # Native "any" allows a positive count alone to activate a hidden
        # timer. It cannot implement "timer AND (count OR equipped)".
        if not evaluate("any", False, *checks, 2, 0):
            raise RuntimeError("Review the native 'any' activation rule.")
        for primary in (False, True):
            for stock in (0, 1, 2, 3, "secret"):
                for equipped in (0, 13, 14):
                    shown = evaluate("all", primary, *checks, stock, equipped)
                    enough = stock in (2, 3)
                    worn = equipped == slot if slot else equipped != 0
                    if shown != (primary and enough and worn):
                        raise RuntimeError("Unexpected FA item activation result.")
    _verify_inventory(harness, events, lua, execute, build)


def _verify_inventory(harness: Any, events: dict, lua: Any, execute: Any, build: Any) -> None:
    """Drive the native Item Count state through FA's indexed text substitution."""
    render = execute(b"""
        return function(test, n, index, total, token)
          count = n
          local primary = {show=true, stacks=99}
          local region = {state=primary, states={[1]=primary, [index]={}}}
          local state = region.states[index]
          state.show = test(state, "BAG_UPDATE_DELAYED")
          -- All other triggers are active in this fixture.
          local active = state.show and total or total-1
          triggerState.test = {disjunctive="all", triggerCount=active, numTriggers=total}
          if not combine("test") then return nil end
          return Private.ReplacePlaceHolders(token, region, nil, false, {})
        end
    """)
    count = ItemCount(type="item_count", item_id=13446, minimum=2)
    gear = ItemEquipped(type="item_equipped", item_id=20130, slot=13)
    other = ItemCount(type="item_count", item_id=13444, minimum=1)
    prototype = execute(b"return " + events["Item Count"].text)
    for filters, index in (
        ((), 2),
        ((gear,), 3),
        ((gear, other), 4),
        ((gear, count), 3),
        ((count, gear), 2),
    ):
        total = 1 + len(filters) + int(count not in filters)
        icon = item_icon(
            Item(type="item", item_id=13446),
            activation=Activation(filters=filters) if filters else None,
            inventory_count=13446,
        )
        original = History.start(icon).current
        saved = History.start(harness.check_import(icon)).current
        verify_reexport(original, saved)
        row = as_table(saved.original["d"])
        triggers = as_table(row["triggers"])
        text = as_table(as_table(row["subRegions"])[2])
        token = f"%{index}.stacks"
        if (
            triggers["activeTriggerMode"] != 1
            or triggers["disjunctive"] != "all"
            or total not in triggers
            or total + 1 in triggers
            or text["type"] != "subtext"
            or text["text_text"] != token
            or text["text_visible"] is not True
        ):
            raise RuntimeError("Inventory count lost its source, visibility or timer.")
        expected = dict(
            type="item",
            event="Item Count",
            itemName=13446,
            use_itemName=True,
            use_exact_itemName=True,
        )
        if count in filters:
            expected.update(use_count=True, count=2, count_operator=">=")
        if not equal(as_table(triggers[index])["trigger"], expected):
            raise RuntimeError("Inventory display added an unexpected count restriction.")
        test = execute(build(prototype, lua.table_from(expected)))
        for stock in (0, 1, 2, 19, "secret"):
            hidden = count in filters and stock in (0, 1, "secret")
            if render(test, stock, index, total, token) != (None if hidden else str(stock)):
                raise RuntimeError(f"Inventory display failed for trigger {index} at {stock}.")
