"""Run manually or in CI. Load only digest-checked upstream code and local test stubs."""

import argparse
import secrets
from pathlib import Path
from typing import Any

from activation_cases import verify_activation, verify_load
from build_catalogue import declarations, fields, parse, scalar
from conversion_cases import cooldown_group, mixed_foreverauras_group, weakauras_group
from display_cases import verify_displays
from lupa.lua51 import LuaRuntime
from migration_cases import cases
from pins import EXAMPLES, FIXTURES, HARNESS, MIGRATION, source
from resource_cases import verify_resources

from aura_goblin import aura_filters, borders, icon_style
from aura_goblin.aura_filters import AuraFilters
from aura_goblin.codec import ALPHABET, MAX_PASTE, decode, encode
from aura_goblin.compatibility import PACK
from aura_goblin.conversion import Choice, assess, convert
from aura_goblin.cooldowns import SHOW as COOLDOWN_SHOW
from aura_goblin.cooldowns import EquipmentSlot, Item, cooldown_icon, item_icon
from aura_goblin.custom_code import findings as code_findings
from aura_goblin.document import GROUPS, Document, inspect
from aura_goblin.duration import TotalDuration
from aura_goblin.editing import (
    AddAura,
    Arrange,
    Caster,
    Countdown,
    CountText,
    Glow,
    MakeCopy,
    MissingGlow,
    Offset,
    Proposal,
    Rename,
    Reorder,
    Resize,
    SetAuraFilters,
    SetAuraSource,
    SetBorder,
    SetCooldownGrey,
    SetDuration,
    SetGlowStyle,
    SetIconStyle,
    SetProperties,
    Texts,
    Visibility,
    WarningColor,
    as_table,
    trigger_of,
    verify_reexport,
)
from aura_goblin.groups import SIZED, is_group, nodes
from aura_goblin.history import History
from aura_goblin.migrations import FLOOR, TARGET, migrate
from aura_goblin.recipes import RECIPES, group_preset
from aura_goblin.serialization import AuraError, Table, equal
from aura_goblin.spells import by_key, mapped_icon, rank_icon, spell_icon
from aura_goblin.spells import resolve as resolve_spell


def check_export(path: Path) -> tuple[Document, str]:
    """Bound input in Python before handing either string to the reference codecs."""
    with path.open("rb") as stream:
        raw = stream.read(MAX_PASTE + 1)
    if len(raw) > MAX_PASTE:
        raise AuraError("Pasted export exceeds 256 KiB.")
    try:
        document = inspect(raw.decode("utf-8-sig"))
    except UnicodeDecodeError:
        raise AuraError("Save the export as a UTF-8 text file.") from None
    generated = encode(document.original)
    if inspect(generated).displays != document.displays:
        raise AuraError("Round trip changed display identities or hierarchy.")
    return document, generated


def summary(document: Document) -> str:
    """Omit all user-provided display names, UIDs and unstructured strings."""
    version = document.addon_version or ""
    parts = version.split(".")
    if not (
        2 <= len(parts) <= 4
        and all(1 <= len(p) <= 5 and p.isascii() and p.isdigit() for p in parts)
    ):
        version = "unknown"
    shape = document.displays[0].region
    if shape in GROUPS:
        shape = "nested group" if document.transmission == 2000 else "flat group"
    elif shape != "icon":
        shape = "single display"
    return (
        f"{shape}, {len(document.displays)} display(s), addon {version}, "
        f"transmission {document.transmission}, highest schema {document.highest_schema}"
    )


def _approve_all(document: Document) -> tuple[dict[str, Choice], str] | None:
    """Rebuild or keep what can be carried over and omit the rest, with every forced omission."""
    conversion = assess(document)
    if conversion.blocked:
        return None
    members = conversion.findings[1:] if is_group(document) else conversion.findings
    choices: dict[str, Choice] = {
        f.node: f.options[0] if f.options != ["omit"] else "omit" for f in members
    }
    for finding in members:
        if choices[finding.node] == "omit":
            choices.update(dict.fromkeys(finding.forces, "omit"))
    return choices, conversion.review_id


def _standalone(row: Table, version: str | None) -> str:
    if not version:
        raise RuntimeError("Expected a versioned display for the standalone import check")
    data = {k: v for k, v in row.items() if k != "parent"}
    return encode({"m": "d", "v": 1421, "s": version, "d": data})


def _verify_conversion(lua: Any, harness: Any, document: Document) -> str:
    approved = _approve_all(document)
    if approved is None:
        return "conversion not offered."
    try:
        result = convert(document, *approved)
    except AuraError as exc:
        return f"conversion refused ({exc})"
    # Rebuilding a nested WA group flattens its containers. Pair only surviving leaves.
    choices = approved[0]
    survivors = [
        n for n in nodes(document) if n.display.region not in GROUPS and choices[n.id] != "omit"
    ]
    saved = harness.check_import(result.paste)
    leaves = [n for n in nodes(inspect(saved)) if n.display.region not in GROUPS]
    names = []
    rebuilt = 0
    for old, new in zip(survivors, leaves, strict=True):
        if choices[old.id] != "rebuild":
            continue
        if trigger_of(new.data).get("type") == "spell":
            trigger = trigger_of(old.data)
            harness.check_cooldown(
                _standalone(new.data, PACK.addon),
                lua.table_from(COOLDOWN_REFERENCE),
                trigger["spellName"],
                trigger["genericShowOn"],
            )
            rebuilt += 1
        else:
            names.append(new.display.name)
    rebuilt += harness.check_conversion(saved, lua.table_from(names))
    if rebuilt != len(result.rebuilt):
        raise RuntimeError("A rebuilt icon was not verified")
    return (
        f"converted with {len(result.omitted)} omitted and {rebuilt} rebuilt icon(s) "
        "passing the pinned validation."
    )


def _verify_edits(harness: Any, document: Document) -> str:
    """Resize one display and make a copy of a code-free export, then import both in Lua."""
    if next(code_findings(document), None):
        return "custom code, so edits, copies and Lua imports were skipped."
    try:
        history = History.start(document.paste)
    except AuraError as exc:
        return f"not editable ({exc})"
    sized = [node for node in nodes(document) if node.display.region in SIZED]
    if sized:
        node, row = sized[-1], sized[-1].data
        width, height = row.get("width", 64), row.get("height", 64)
        assert isinstance(width, int | float) and isinstance(height, int | float)
        resize = Resize(op="resize", target=node.id, width=int(width) + 4, height=int(height) + 4)
        edited = history.apply(Proposal(base_revision=0, operations=(resize,)))
        saved = inspect(harness.check_import(edited.current.paste))
        if saved.displays != document.displays:
            raise RuntimeError("Resize changed identities or hierarchy")
    copied = history.apply(Proposal(base_revision=0, operations=(MakeCopy(op="make_copy"),)))
    harness.check_copy(document.paste.strip(), copied.current.paste)
    harness.check_copy(document.paste.strip(), harness.check_import(copied.current.paste))
    resized = f"resized {sized[-1].id}, " if sized else ""
    return f"{resized}copied and imported beside the original in Lua."


def _glowing_tracker() -> str:
    """Seal tracker whose Judgement row glows the seal row by action and by condition."""
    data = decode(group_preset("paladin"))
    children = as_table(data["c"])
    seal, judgement = as_table(children[1]), as_table(children[2])
    glow = {"glow_action": "show", "glow_frame_type": "FRAMESELECTOR", "glow_type": "buttonOverlay"}
    actions = dict(as_table(judgement.get("actions", {})))
    start = dict(as_table(actions.get("start", {})))
    actions["start"] = {**start, **glow, "glow_frame": f"WeakAuras:{seal['id']}"}
    change = {"property": "glowexternal", "value": {**glow, "glow_frame": "ForeverAuras:Elsewhere"}}
    condition = {"check": {"trigger": 1, "variable": "show", "value": 1}, "changes": {1: change}}
    conditions = dict(as_table(judgement.get("conditions", {})))
    conditions[len(conditions) + 1] = condition
    judgement = {**judgement, "actions": actions, "conditions": conditions}
    return encode({**data, "c": {**children, 2: judgement}})


# Trigger of a spell cooldown icon exported from ForeverAuras 1.4.74 and used in game.
COOLDOWN_REFERENCE = {
    "type": "spell",
    "use_alwaystrue": True,
    "subeventSuffix": "_CAST_START",
    "use_genericShowOn": True,
    "genericShowOn": "showOnCooldown",
    "names": {},
    "debuffType": "HELPFUL",
    "use_spellName": True,
    "spellIds": {},
    "event": "Cooldown Progress (Spell)",
    "unit": "player",
    "subeventPrefix": "SPELL",
    "use_track": True,
    "spellName": 20421,
}


def _verify_cooldown_conversion(lua: Any, harness: Any) -> None:
    group = inspect(cooldown_group())
    single = inspect(_standalone(nodes(group)[1].data, group.addon_version))
    for document in (group, single):
        review = assess(document)
        icons = [f.node for f in review.findings if not f.container]
        result = convert(document, dict.fromkeys(icons, "rebuild"), review.review_id)
        if result.omitted or len(result.rebuilt) != len(icons):
            raise RuntimeError("Expected all Classic cooldowns to be rebuilt")
        if next(code_findings(inspect(result.paste)), None):
            raise RuntimeError("Converted timers contain custom code")
        harness.check_converted_cooldowns(
            document.paste, result.paste, lua.table_from(COOLDOWN_REFERENCE)
        )
    print("Verified converted standalone and grouped Classic spell cooldowns after Lua import")


def _verify_cooldown_grey(harness: Any, events: dict, when: str) -> None:
    """Exercise the pinned conditionTest with the needle from each imported timer."""
    lua = LuaRuntime()
    lua.globals().GetTime = lambda: 100
    for paste in (
        cooldown_icon("Judgement", "PALADIN", (20271,)),
        item_icon(Item(type="item", item_id=20130), inventory_count=20130),
        item_icon(EquipmentSlot(type="equipment_slot", slot=13)),
    ):
        original = (
            History.start(paste)
            .apply(
                Proposal(
                    base_revision=0,
                    operations=(SetCooldownGrey(op="set_cooldown_grey", when=when),),
                )
            )
            .current
        )
        saved = History.start(harness.check_import(original.paste)).current
        verify_reexport(original, saved)
        icon = as_table(saved.original["d"])
        rule = as_table(as_table(icon["conditions"])[1])
        check = as_table(rule["check"])
        change = as_table(as_table(rule["changes"])[1])
        assert check["trigger"] == 1 and change == {"property": "desaturate", "value": True}
        event = trigger_of(icon)["event"]
        args = fields(events[event])["args"]
        (test,) = [
            lua.eval(fields(arg)["conditionTest"].text)
            for field in args.named_children
            if (arg := field.child_by_field_name("value")) is not None
            and scalar(fields(arg).get("name")) == check["variable"]
        ]
        for expiry, gcd, cooling in ((0, False, False), (130, False, True), (101, True, False)):
            state = lua.table(show=True, expirationTime=expiry, gcdCooldown=gcd, enabled=1)
            assert test(state, check["value"]) is (cooling == (when == "on_cooldown")), event
        if event == "Cooldown Progress (Spell)":
            for active in (False, True, None):
                state = lua.table(show=True, progressType="durationObject", onCooldown=active)
                assert test(state, check["value"]) is (active is (when == "on_cooldown"))
    print(f"Verified grey_when={when} with native spell, item and slot condition tests")


def _verify_native_builder(harness: Any, fetch: bool) -> None:
    """Check only synthetic displays against trusted, hash-pinned FA functions."""
    root = parse(source("Prototypes", fetch))
    prototypes = declarations(root)
    events = fields(prototypes["Private.event_prototypes"])
    for when in ("ready", "on_cooldown"):
        _verify_cooldown_grey(harness, events, when)
    lua = LuaRuntime()
    for target, event, watcher, number, signal in (
        (
            Item(type="item", item_id=20130),
            "Cooldown Progress (Item)",
            "WatchItemCooldown",
            20130,
            "ITEM_COOLDOWN_CHANGED:20130",
        ),
        (
            EquipmentSlot(type="equipment_slot", slot=13),
            "Cooldown Progress (Equipment Slot)",
            "WatchItemSlotCooldown",
            13,
            "ITEM_SLOT_COOLDOWN_ITEM_CHANGED:13",
        ),
    ):
        prototype = fields(events[event])
        # Supply just the expected registration callback. A GCD watch or the wrong
        # item/slot callback will fail. Never evaluate a string from the icon.
        load = lua.eval(prototype["loadFunc"].text)
        internal_events = lua.eval(prototype["internal_events"].text)
        for show in ("always", "cooldown"):
            original = History.start(item_icon(target, show)).current
            saved = History.start(harness.check_import(original.paste)).current
            verify_reexport(original, saved)
            trigger = trigger_of(as_table(saved.original["d"]))
            if trigger["type"] != "item" or trigger["event"] != event:
                raise RuntimeError("Unexpected item cooldown trigger")
            watched: list[int] = []
            lua.globals().WeakAuras = lua.table_from({watcher: watched.append})
            data = lua.table_from(dict(trigger))
            load(data)
            if watched != [number] or signal not in internal_events(data).values():
                raise RuntimeError("Unexpected item cooldown registration")
        styled = (
            History.start(item_icon(target, inventory_count=13446))
            .apply(
                Proposal(
                    base_revision=0,
                    operations=(
                        Countdown(
                            op="set_countdown", size=10, font="Arial Narrow", color="#AABBCC"
                        ),
                        CountText(
                            op="set_count_text",
                            size=10,
                            anchor="TOPRIGHT",
                            outline="NONE",
                            shadow_x=1,
                            shadow_y=-1,
                            shadow_opacity=0.5,
                        ),
                    ),
                )
            )
            .current
        )
        verify_reexport(styled, History.start(harness.check_import(styled.paste)).current)
    print("Verified styled countdown and inventory text on item and equipment icons")
    print("Verified item and equipment slot cooldown imports, watches and event registrations")
    core = parse(source("ForeverAuras", fetch))
    verify_load(harness, core, prototypes["Private.load_prototype"])
    print(
        "Verified 162 class checks, 216 load combinations and options checks with the pinned FA compiler"
    )
    verify_activation(harness, core, events, fetch)
    print("Verified pinned FA count and equipment filters with 60 synthetic activation cases")
    print("Verified indexed stock text, zero stock and minimum-count reuse with pinned FA")
    verify_resources(harness, core, events, fetch)
    print(
        "Verified native health and power, form swaps, numeric text, filters and conditional styling with simulated unit data"
    )
    verify_displays(harness, core, prototypes, fetch)
    print("Verified native bars, standalone text and mixed HUD edits with pinned FA")


def _verify_aura_retarget(lua: LuaRuntime, harness: Any) -> None:
    """Keep layout and caster independent of the aura's matching strategy."""
    family, group = keys = ("priest/Power Word: Fortitude", "priest/Prayer of Fortitude")
    ids = lua.table_from(list(by_key()[family].ids))
    all_ids = lua.table_from([i for key in keys for i in by_key()[key].ids])
    exact = spell_icon(None, 1243, target=False, own_only=True)
    labelled = rank_icon(keys, target=False, own_only=False)
    change = SetAuraSource(op="set_aura_source", spell=family)
    for original, extra in (
        (exact, Caster(op="set_caster", caster="any")),
        (labelled, Glow(op="set_expiry_glow", below_seconds=5)),
    ):
        proposal = Proposal(base_revision=0, operations=(change, extra))
        single = History.start(original).apply(proposal).current.paste
        for paste in (single, harness.check_import(single)):
            harness.check_spell(paste, ids, "player", False, "HELPFUL")
            History.start(paste)
        union = SetAuraSource(op="set_aura_source", spells=(family, group))
        proposal = Proposal(base_revision=0, operations=(union,))
        multiple = History.start(single).apply(proposal).current.paste
        for paste in (multiple, harness.check_import(multiple)):
            harness.check_union(paste, "player", "HELPFUL", all_ids)
            History.start(paste)
    print("Verified any-caster aura source changes on plain and labelled displays")


def _verify_aura_filters(lua: LuaRuntime, harness: Any) -> None:
    """Check the player/target vocabulary against pinned FA and exercise both filter paths."""
    display = harness.private.BlizzardAuraDisplay
    native_keys = {row[1] for row in display.nativeFilters.values()} - {"PLAYER"}
    boolean_keys = {row[1] for row in display.booleanFilters.values()} - {
        "nameplateShowAll",
        "nameplateShowPersonal",
    }
    if native_keys != aura_filters.NATIVE.keys() or boolean_keys != aura_filters.BOOLEAN.keys():
        raise RuntimeError("Aura flag keys differ from pinned FA")
    if {key or "Enrage" for key in display.dispelTypes} != set(aura_filters.DISPELS):
        raise RuntimeError("Dispel types differ from pinned FA")
    for kind, excluded in (
        ("HARMFUL", aura_filters.BUFF_ONLY),
        ("HELPFUL", aura_filters.DEBUFF_ONLY),
    ):
        trigger = lua.table_from({"debuffType": kind})
        if {k for k in aura_filters.FLAGS if not display.FilterApplies(k, trigger)} != excluded:
            raise RuntimeError(f"Aura flag restrictions differ for {kind}")

    match = TotalDuration(operator="=", seconds=27)
    for polarity, filters, native, candidates in (
        (
            "debuff",
            AuraFilters(
                # Lua serializes a set of keys and can change their order.
                include_dispel_types=("Curse", "Bleed"),
                exclude_dispel_types=("Poison",),
                aura_flags={"isBossAura": False, "CROWD_CONTROL": True, "RAID_IN_COMBAT": False},
            ),
            "HARMFUL|CROWD_CONTROL|!RAID_IN_COMBAT",
            {
                "includeDispelTypes": {"Bleed": True, "Curse": True},
                "excludeDispelTypes": {"Poison": True},
                "isBossAura": False,
            },
        ),
        (
            "buff",
            AuraFilters(
                include_dispel_types=("Enrage",),
                aura_flags={"isFromPlayerOrPlayerPet": True, "CANCELABLE": False},
            ),
            "HELPFUL|PLAYER|!CANCELABLE",
            {"includeDispelTypes": {"": True}, "isFromPlayerOrPlayerPet": True},
        ),
    ):
        source_icon = spell_icon(
            None, 1234321, target=False, own_only=polarity == "buff", aura_type=polarity
        )
        proposal = Proposal(
            base_revision=0,
            operations=(
                SetDuration(op="set_duration", match_by_duration=match),
                SetAuraFilters(op="set_aura_filters", aura_filters=filters),
            ),
        )
        edited = History.start(source_icon).apply(proposal).current
        saved = harness.check_import(edited.paste)
        verify_reexport(edited, History.start(saved).current)
        harness.check_total_duration(
            saved, match.operator, match.seconds, native, lua.table_from(candidates, recursive=True)
        )


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true", help="Download pinned Lua sources")
    parser.add_argument("--generate", action="store_true", help="Replace synthetic fixtures")
    parser.add_argument("--verify", type=Path, nargs="+", help="Check local game exports offline")
    parser.add_argument(
        "--against", type=Path, help="Compare one re-export to the original M1 icon"
    )
    args = parser.parse_args()
    if args.against and len(args.verify or []) != 1:
        parser.error("--against requires one --verify file.")
    if args.verify and (args.fetch or args.generate):
        parser.error("Run --verify separately from downloading or generating fixtures.")
    files = {name: source(name, args.fetch) for name in HARNESS}
    lua = LuaRuntime(unpack_returned_tuples=True)
    libraries = lua.table()
    for name in ("LibSerialize", "LibDeflate"):
        libraries[name] = lua.execute(files.pop(name), name=name)
    harness = lua.execute(Path(__file__).with_name("reference.lua").read_bytes(), libraries)
    for name, code in files.items():
        lua.execute(code, "ForeverAuras", harness.private, name=name)
    for name in MIGRATION:
        lua.execute(source(name, args.fetch), "ForeverAuras", harness.private, name=name)
    if args.verify:
        for index, path in enumerate(args.verify, 1):
            try:
                document, generated = check_export(path)
                if args.against:
                    original, _ = check_export(args.against)
                    verify_reexport(original, document)
                    print("M1 icon matches original including identity and settings.")
            except AuraError as exc:
                parser.exit(1, f"Export {index} failed: {exc}\n")
            except OSError:
                parser.exit(1, f"Could not read export {index}.\n")
            # Untrusted exports only reach StringToTable as data. Never run import hooks.
            harness.compare(document.paste.strip(), generated)
            print(f"Export {index} passed Python and Lua round trips ({summary(document)}).")
            print(f"Export {index}: {_verify_edits(harness, document)}")
            print(f"Export {index}: {_verify_conversion(lua, harness, document)}")
        return
    for shape in ("icon", "flat", "nested"):
        path = FIXTURES / f"{shape}.txt"
        fresh = harness.export(shape)
        document = inspect(fresh)
        generated = encode(document.original)
        harness.compare(fresh, generated)
        prepared = inspect(harness.check_import(generated))
        if document.displays != prepared.displays:
            raise RuntimeError(f"Import changed {shape} identities or hierarchy")
        if args.generate:
            FIXTURES.mkdir(parents=True, exist_ok=True)
            path.write_text(fresh + "\n", encoding="ascii")
        saved, regenerated = check_export(path)
        if not equal(document.original, saved.original):
            raise RuntimeError(f"Fixture drift for {shape}")
        harness.compare(saved.paste.strip(), regenerated)
        print(f"Verified {shape} through Transmission.lua")
    nested_path = EXAMPLES / "m0-nested.txt"
    if args.generate:
        uid = "".join(secrets.choice(ALPHABET) for _ in range(11))
        nested = harness.nested_example(group_preset("paladin"), uid)
        inspect(nested)
        nested_path.write_text(nested + "\n", encoding="ascii")
    for paste in (
        RECIPES["druid"](),
        (EXAMPLES / "rejuvenation.txt").read_text(encoding="ascii").strip(),
    ):
        harness.check_candidate(paste)
        harness.check_candidate(harness.check_import(paste))
    print("Verified Druid Rejuvenation ranks, caster filter and glow threshold")
    for paste in (
        group_preset("paladin"),
        (EXAMPLES / "paladin-seals.txt").read_text(encoding="ascii").strip(),
        nested_path.read_text(encoding="ascii").strip(),
    ):
        harness.check_paladin(paste)
        harness.check_paladin(harness.check_import(paste))
    print("Verified Paladin tracker layout, text bindings and spell filters")
    for name, ids in PACK.effects["paladin/Judgement"].names.items():
        own = History.start(mapped_icon("paladin/Judgement", name, target=True, own_only=True))
        any_caster = own.apply(
            Proposal(base_revision=0, operations=(Caster(op="set_caster", caster="any"),))
        )
        for draft, mine in ((own, True), (any_caster, False)):
            saved = harness.check_import(draft.current.paste)
            harness.check_judgement(saved, name, lua.table_from(list(ids)), mine)
            History.start(saved)
    print("Verified individual Judgement effect IDs for own and all casters")
    effects = ("Judgement of Wisdom", "Judgement of Light")
    group = PACK.effects["paladin/Judgement"]
    for keys in (PACK.templates["seal"].families, ("druid/Rejuvenation", "druid/Regrowth")):
        paste = rank_icon(keys, target=False, own_only=True)
        ranks = [number for key in keys for number in by_key()[key].ids]
        for checked in (paste, harness.check_import(paste)):
            harness.check_union(checked, "player", "HELPFUL|PLAYER", lua.table_from(ranks))
    paste = mapped_icon("paladin/Judgement", effects, target=True, own_only=True)
    ids = [number for effect in effects for number in group.names[effect]]
    for checked in (paste, harness.check_import(paste)):
        harness.check_union(checked, "target", "HARMFUL|PLAYER", lua.table_from(ids))
    print("Verified multi-family and named-effect filters against pinned FA candidate IDs")
    _verify_aura_retarget(lua, harness)
    proposal = Proposal(
        base_revision=0,
        operations=(
            Resize(op="resize", width=60, height=60),
            Offset(op="set_screen_offset", x=0, y=-90),
            Glow(op="set_expiry_glow", below_seconds=4),
        ),
    )
    for paste, index in ((RECIPES["druid"](), 2), (RECIPES["seal"](), 5)):
        edited = History.start(paste).apply(proposal).current
        saved = harness.check_import(edited.paste)
        harness.check_edit(saved, index)
        History.start(saved)
    print("Verified standalone edits after import, migration and re-export")
    for paste in (group_preset("paladin"), nested_path.read_text(encoding="ascii").strip()):
        start = History.start(paste)
        last = f"node_{len(start.current.displays)}"
        edited = start.apply(
            Proposal(
                base_revision=0,
                operations=(Resize(op="resize", target=last, width=52, height=40),),
            )
        ).apply(
            Proposal(
                base_revision=1,
                operations=(Glow(op="set_expiry_glow", target="node_2", below_seconds=3),),
            )
        )
        saved = harness.check_import(edited.current.paste)
        harness.check_paladin(saved)
        harness.check_group_edit(saved)
        if History.start(saved).current.displays != start.current.displays:
            raise RuntimeError("Group edit changed identities or hierarchy")
    print("Verified scoped group edits after import and re-export")
    for paste in (
        RECIPES["druid"](),
        group_preset("paladin"),
        _glowing_tracker(),
        nested_path.read_text(encoding="ascii").strip(),
    ):
        copied = History.start(paste).apply(
            Proposal(base_revision=0, operations=(MakeCopy(op="make_copy"),))
        )
        harness.check_copy(paste, copied.current.paste)
        harness.check_copy(paste, harness.check_import(copied.current.paste))
    print("Verified separate copies import beside the original without matching it")
    group = inspect(weakauras_group())
    approved = _approve_all(group)
    if approved is None:
        raise RuntimeError("Synthetic conversion was blocked")
    converted = convert(group, *approved)
    if harness.check_conversion(harness.check_import(converted.paste)) != 2:
        raise RuntimeError("Expected two rebuilt buff icons")
    _verify_cooldown_conversion(lua, harness)
    nested = inspect(harness.nested_example(group_preset("paladin"), "AGnestfix01"))
    review = assess(nested)
    sub = next(f for f in review.findings[1:] if f.container)
    choices: dict[str, Choice] = {f.node: "keep" for f in review.findings[1:]}
    choices.update(dict.fromkeys([sub.node, *sub.forces], "omit"))
    flat = convert(nested, choices, review.review_id)
    harness.check_conversion(harness.check_import(flat.paste))
    mixed = inspect(mixed_foreverauras_group())
    review = assess(mixed)
    picks: dict[str, Choice] = {f.node: f.options[0] for f in review.findings[1:]}
    if [f.verdict for f in review.findings] != ["keep", "keep", "unsupported", "rebuild"]:
        raise RuntimeError("Mixed group verdicts changed")
    converted = convert(mixed, picks, review.review_id)
    if harness.check_conversion(harness.check_import(converted.paste), True) != 2:
        raise RuntimeError("Expected a kept and a rebuilt Modern icon")
    for key, spell_id, target, mine, polarity in (
        ("paladin/Blessing of Might", None, False, False, "buff"),
        ("warlock/Corruption", None, True, True, "debuff"),
        ("paladin/Righteous Fury", None, False, True, "buff"),
        (None, 1234321, True, False, "debuff"),
        (None, 25771, False, False, "debuff"),
        (None, 11196, False, True, "debuff"),
        (None, 8733, True, False, "buff"),
    ):
        made = spell_icon(key, spell_id, target=target, own_only=mine, aura_type=polarity)
        ids = by_key()[key].ids if key else (spell_id,)
        for paste in (made, harness.check_import(made)):
            harness.check_spell(
                paste,
                lua.table_from(list(ids)),
                "target" if target else "player",
                mine,
                "HARMFUL" if polarity == "debuff" else "HELPFUL",
            )
    print("Verified any-spell icons for ranked, single and exact IDs on both units")
    private = Path(".local/m2/fa-mixed.txt")
    if private.exists():
        row = decode(private.read_text(encoding="utf-8").strip())["c"][1]
        if dict(row["triggers"][1]["trigger"]) != COOLDOWN_REFERENCE:
            raise RuntimeError("The cooldown reference no longer matches the private export")
    for key, number, show in (
        ("paladin/Judgement", None, "always"),
        ("priest/Power Word: Shield", None, "cooldown"),
        (None, 1234321, "ready"),
    ):
        label, player_class, ids = resolve_spell(key or f"id/{number}")
        made = cooldown_icon(label, player_class, ids, show)
        for paste in (made, harness.check_import(made)):
            harness.check_cooldown(
                paste, lua.table_from(COOLDOWN_REFERENCE), min(ids), COOLDOWN_SHOW[show]
            )
    print("Verified cooldown icons import unchanged with the reference cooldown trigger")
    for paste, properties in (
        (cooldown_icon(*resolve_spell("paladin/Judgement")), {"zoom": 0.2, "cooldownEdge": True}),
        (RECIPES["druid"](), {"zoom": 0.35, "cooldownSwipe": False}),
    ):
        native = SetProperties(op="set_properties", properties=properties)
        edited = History.start(paste).apply(Proposal(base_revision=0, operations=(native,)))
        saved = History.start(harness.check_import(edited.current.paste)).current
        verify_reexport(edited.current, saved)
        row = as_table(saved.original["d"])
        if any(not equal(row[key], value) for key, value in properties.items()):
            raise RuntimeError("A native icon property changed during Lua import")
    print("Verified native zoom, edge and swipe settings after Lua import and re-export")
    lua.execute(
        source("SecretAuraGlow", args.fetch),
        "ForeverAuras",
        harness.glowPrivate,
        name="SecretAuraGlow",
    )
    for style in (
        icon_style.GlowStyle(glowType="Pixel", glowThickness=3, glowLines=3),
        icon_style.GlowStyle(glowType="Proc", glowDuration=1.5),
        icon_style.GlowStyle(glowType="ACShine", glowLines=3),
        icon_style.GlowStyle(glowType="buttonOverlay", glowFrequency=0.8),
    ):
        style = style.model_copy(update={"color": "#FF0000", "glowXOffset": 2, "glowYOffset": -1})
        edited = History.start(RECIPES["druid"]()).apply(
            Proposal(
                base_revision=0,
                operations=(
                    SetIconStyle(
                        op="set_icon_style",
                        style=icon_style.IconStyle(
                            alpha=0.6,
                            color="#FF6600",
                            keepAspectRatio=True,
                            inverse=True,
                            displayIcon=135940,
                        ),
                    ),
                    SetGlowStyle(op="set_glow_style", style=style),
                ),
            )
        )
        saved = harness.check_import(edited.current.paste)
        verify_reexport(edited.current, History.start(saved).current)
        harness.check_glow_style(saved, style.glowType)
    print("Verified static icon styling and four native Modern aura glow renderers")
    border = borders.Border(
        color="#FF8000",
        size=3,
        offset=-1,
        opacity=0.5,
        texture="Square Full White",
        pixel_perfect=True,
        layer_alpha=0.75,
    )
    for name in ("SubRegionPrototype", "Border", "BorderOptions"):
        lua.execute(source(name, args.fetch), "ForeverAuras", harness.borderPrivate, name=name)
    for preset in (RECIPES["druid"](), cooldown_icon(*resolve_spell("paladin/Judgement"))):
        framed = History.start(preset).apply(
            Proposal(base_revision=0, operations=(SetBorder(op="set_border", border=border),))
        )
        saved = harness.check_import(framed.current.paste)
        verify_reexport(framed.current, History.start(saved).current)
        harness.check_border(saved, lua.table_from(dict(borders.DEFAULT), recursive=True))
    print("Verified aura and cooldown borders with the pinned FA defaults, options and renderer")
    lua.execute(
        source("DurationText", args.fetch), "ForeverAuras", harness.private, name="DurationText"
    )
    for fmt in (None, "seconds"):
        draft = History.start(RECIPES["druid"]()).apply(
            Proposal(
                base_revision=0,
                operations=(
                    SetProperties(op="set_properties", properties={"zoom": 0.2}),
                    Countdown(op="set_countdown", size=10, font="Quazi", time_format=fmt),
                ),
            )
        )
        harness.check_zoom_timer(harness.check_import(draft.current.paste), fmt is None)
    print("Verified 20% artwork zoom and compact versus seconds-only FA countdown rules")
    _verify_native_builder(harness, args.fetch)
    for operator in ("=", "<=", ">="):
        match = TotalDuration(operator=operator, seconds=23.5)
        history = History.start(RECIPES["druid"]()).apply(
            Proposal(
                base_revision=0,
                operations=(SetDuration(op="set_duration", match_by_duration=match),),
            )
        )
        harness.check_total_duration(history.current.paste, operator, match.seconds)
    print("Verified native total-duration matching and absence of spell filters with pinned FA")
    _verify_aura_filters(lua, harness)
    print("Verified dispel types and aura flags combined with total duration after Lua re-export")
    buff = AddAura(op="add_aura", spell="paladin/Blessing of Might")
    cooldown = AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown", show="ready")
    reordered = 0
    for paste in (
        group_preset("paladin"),
        (EXAMPLES / "m0-nested.txt").read_text(encoding="ascii").strip(),
        RECIPES["seal"](),
    ):
        history = History.start(paste)
        for step, op in enumerate((buff, cooldown, Arrange(op="arrange", layout="row"))):
            history = history.apply(Proposal(base_revision=step, operations=(op,)))
        grown = history.current
        names = [d.name for d in grown.displays if d.name.startswith("Blessing of Might")]
        imported = harness.check_import(grown.paste)
        if harness.check_conversion(imported, lua.table_from(names)) != 1:
            raise RuntimeError("The added buff icon did not validate")
        made = [d for d in grown.displays if d.name.startswith("Judgement cooldown")][0]
        row = next(n.data for n in nodes(grown) if n.display.name == made.name)
        harness.check_cooldown(
            _standalone(row, grown.addon_version),
            lua.table_from(COOLDOWN_REFERENCE),
            row["triggers"][1]["trigger"]["spellName"],
            "showOnReady",
        )
        last = nodes(grown)[-1].id
        try:
            moved = history.apply(
                Proposal(
                    base_revision=3,
                    operations=(Reorder(op="reorder", target=last, position=1),),
                )
            ).current
        except AuraError as error:
            if "without subgroups" not in str(error):
                raise
            moved = None
        if moved is not None:
            harness.check_import(moved.paste)
            reordered += 1
        if not is_group(History.start(paste).current):
            taken = next(d.name for d in grown.displays if d.name.startswith("Blessing of Might"))
            harness.check_beside(grown.paste, taken)
    tracker = group_preset("paladin")
    once = History.start(tracker).apply(Proposal(base_revision=0, operations=(cooldown,)))
    harness.check_update(tracker, once.current.paste)
    renamed = History.start(tracker).apply(
        Proposal(
            base_revision=0,
            operations=(
                Rename(op="rename", display_name="Paladin reminders"),
                Rename(op="rename", target="node_2", display_name="My seal"),
                Rename(op="rename", target="node_3", display_name="Target debuffs"),
            ),
        )
    )
    harness.check_update(tracker, renamed.current.paste, True)
    print("Verified renamed groups and children retain UIDs and links in the FA update dialog")
    print("Verified added buff and cooldown icons and a row layout in flat, nested and new groups")
    print("Verified a grown group imports as an update, and a new HUD beside a same-named aura")
    print(f"Verified {reordered} reordered groups import (groups with subgroups are refused)")
    hidden = History.start(RECIPES["seal"]()).apply(
        Proposal(base_revision=0, operations=(Texts(op="set_texts", name=False, label=False),))
    )
    back = History.start(harness.check_import(hidden.current.paste)).current
    shown = [r.get("text_visible") for r in as_table(back.original["d"])["subRegions"].values()]
    if shown.count(False) != 2:
        raise RuntimeError("Hidden texts did not survive the import")
    print("Verified hidden name and label texts import and stay editable")
    print("Verified a WeakAuras group converts with approved omissions and valid Modern icons")
    print("Verified a ForeverAuras group keeps, rebuilds and omits displays in one copy")
    for row in cases():
        envelope = {"m": "d", "v": 1421, "s": "5.19.0", "d": row}
        expected = {**envelope, "d": migrate(row)}
        harness.check_migration(encode(envelope), encode(expected))
    print(f"Verified schema migrations {FLOOR} to {TARGET} against the pinned Modernize.lua")
    for mode, combined in (("missing", False), ("always", False), ("always", True)):
        draft = History.start(RECIPES["druid"]()).apply(
            Proposal(
                base_revision=0,
                operations=(
                    Visibility(op="set_visibility", mode=mode),
                    Glow(op="set_expiry_glow", below_seconds=4 if combined else "clear"),
                    MissingGlow(op="set_missing_glow", enabled=True),
                ),
            )
        )
        saved = harness.check_import(draft.current.paste)
        harness.check_missing_glow(saved, combined)
        History.start(saved)
    print("Verified missing glow on absent and present samples, alone and with expiry glow")
    for key, make in RECIPES.items():
        target = PACK.templates[key].unit == "target"
        for mode, show in (
            ("active", "showOnActive"),
            ("missing", "showOnMissing"),
            ("always", "showAlways"),
        ):
            for mine in (True, False) if target else (PACK.templates[key].own_only,):
                operations = [Visibility(op="set_visibility", mode=mode)]
                if target:
                    operations.append(Caster(op="set_caster", caster="mine" if mine else "any"))
                if mode != "missing":
                    operations.extend(
                        [
                            Glow(op="set_expiry_glow", below_seconds=4),
                            Countdown(op="set_countdown", size=22),
                            WarningColor(op="set_red_countdown", below_seconds=2),
                        ]
                    )
                draft = History.start(make()).apply(
                    Proposal(base_revision=0, operations=tuple(operations))
                )
                saved = harness.check_import(draft.current.paste)
                harness.check_modes(saved, show, "target" if target else "player", mine)
                History.start(saved)
    print("Verified visibility, caster filters and countdown conditions across four recipes")


if __name__ == "__main__":
    main()
