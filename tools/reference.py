"""Run manually or in CI. Load only digest-checked upstream code and local test stubs."""

import argparse
import secrets
from pathlib import Path
from typing import Any

from conversion_cases import mixed_foreverauras_group, weakauras_group
from lupa.lua51 import LuaRuntime
from migration_cases import cases
from pins import EXAMPLES, FIXTURES, HARNESS, MIGRATION, source

from aura_goblin.candidate import moonfire, rejuvenation
from aura_goblin.codec import ALPHABET, MAX_PASTE, decode, encode
from aura_goblin.conversion import Choice, assess, convert
from aura_goblin.cooldowns import SHOW as COOLDOWN_SHOW
from aura_goblin.cooldowns import cooldown_icon
from aura_goblin.custom_code import findings as code_findings
from aura_goblin.document import GROUPS, Document, inspect
from aura_goblin.editing import (
    AddAura,
    Arrange,
    Caster,
    Countdown,
    Glow,
    MakeCopy,
    Offset,
    Proposal,
    Reorder,
    Resize,
    Texts,
    Visibility,
    WarningColor,
    as_table,
    verify_reexport,
)
from aura_goblin.groups import SIZED, is_group, nodes
from aura_goblin.history import History
from aura_goblin.migrations import FLOOR, TARGET, migrate
from aura_goblin.paladin import judgement_icon, seal_icon, seal_tracker
from aura_goblin.serialization import AuraError, equal
from aura_goblin.spells import by_key, spell_icon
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
    choices: dict[str, Choice] = {
        f.node: f.options[0] if f.options != ["omit"] else "omit" for f in conversion.findings[1:]
    }
    for finding in conversion.findings[1:]:
        if choices[finding.node] == "omit":
            choices.update(dict.fromkeys(finding.forces, "omit"))
    return choices, conversion.review_id


def _verify_conversion(lua: Any, harness: Any, document: Document) -> str:
    approved = _approve_all(document)
    if approved is None or len(document.displays) < 2:
        return "conversion not offered."
    try:
        result = convert(document, *approved)
    except AuraError as exc:
        return f"conversion refused ({exc})"
    # Output rows keep source order minus omissions; validate the rebuilt ones by name.
    choices = approved[0]
    survivors = [n for n in nodes(document) if choices.get(n.id) != "omit"]
    out = inspect(result.paste).displays
    names = [d.name for n, d in zip(survivors, out, strict=True) if choices.get(n.id) == "rebuild"]
    rebuilt = harness.check_conversion(harness.check_import(result.paste), lua.table_from(names))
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
    data = decode(seal_tracker())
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
        nested = harness.nested_example(seal_tracker(), uid)
        inspect(nested)
        nested_path.write_text(nested + "\n", encoding="ascii")
    for paste in (
        rejuvenation(),
        (EXAMPLES / "rejuvenation.txt").read_text(encoding="ascii").strip(),
    ):
        harness.check_candidate(paste)
        harness.check_candidate(harness.check_import(paste))
    print("Verified Druid Rejuvenation ranks, caster filter and glow threshold")
    for paste in (
        seal_tracker(),
        (EXAMPLES / "paladin-seals.txt").read_text(encoding="ascii").strip(),
        nested_path.read_text(encoding="ascii").strip(),
    ):
        harness.check_paladin(paste)
        harness.check_paladin(harness.check_import(paste))
    print("Verified Paladin tracker layout, text bindings and spell filters")
    proposal = Proposal(
        base_revision=0,
        operations=(
            Resize(op="resize", width=60, height=60),
            Offset(op="set_screen_offset", x=0, y=-90),
            Glow(op="set_expiry_glow", below_seconds=4),
        ),
    )
    for paste, index in ((rejuvenation(), 2), (seal_icon(), 5)):
        edited = History.start(paste).apply(proposal).current
        saved = harness.check_import(edited.paste)
        harness.check_edit(saved, index)
        History.start(saved)
    print("Verified standalone edits after import, migration and re-export")
    for paste in (seal_tracker(), nested_path.read_text(encoding="ascii").strip()):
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
        rejuvenation(),
        seal_tracker(),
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
    nested = inspect(harness.nested_example(seal_tracker(), "AGnestfix01"))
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
    for key, spell_id, target, mine in (
        ("paladin/Blessing of Might", None, False, False),
        ("warlock/Corruption", None, True, True),
        ("paladin/Righteous Fury", None, False, True),
        (None, 1234321, True, False),
    ):
        made = spell_icon(key, spell_id, target=target, own_only=mine)
        ids = by_key()[key].ids if key else (spell_id,)
        for paste in (made, harness.check_import(made)):
            harness.check_spell(
                paste, lua.table_from(list(ids)), "target" if target else "player", mine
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
    buff = AddAura(op="add_aura", spell="paladin/Blessing of Might")
    cooldown = AddAura(op="add_aura", spell="paladin/Judgement", kind="cooldown", show="ready")
    reordered = 0
    for paste in (
        seal_tracker(),
        (EXAMPLES / "m0-nested.txt").read_text(encoding="ascii").strip(),
        seal_icon(),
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
            encode(
                {
                    "m": "d",
                    "v": 1421,
                    "s": grown.addon_version,
                    "d": {k: v for k, v in row.items() if k != "parent"},
                }
            ),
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
    tracker = seal_tracker()
    once = History.start(tracker).apply(Proposal(base_revision=0, operations=(cooldown,)))
    harness.check_update(tracker, once.current.paste)
    print("Verified added buff and cooldown icons and a row layout in flat, nested and new groups")
    print("Verified a grown group imports as an update, and a new HUD beside a same-named aura")
    print(f"Verified {reordered} reordered groups import (groups with subgroups are refused)")
    hidden = History.start(seal_icon()).apply(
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
    for make in (rejuvenation, seal_icon, moonfire, judgement_icon):
        target = make in (moonfire, judgement_icon)
        for mode, show in (
            ("active", "showOnActive"),
            ("missing", "showOnMissing"),
            ("always", "showAlways"),
        ):
            for mine in (True, False) if target else (make == rejuvenation,):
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
