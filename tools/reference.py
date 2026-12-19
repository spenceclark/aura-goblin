"""Run manually or in CI. Load only digest-checked upstream code and local test stubs."""

import argparse
import re
import secrets
from pathlib import Path

from lupa.lua51 import LuaRuntime
from migration_cases import cases
from pins import EXAMPLES, FIXTURES, HARNESS, MIGRATION, source

from aura_goblin.candidate import moonfire, rejuvenation
from aura_goblin.codec import ALPHABET, MAX_PASTE, encode
from aura_goblin.document import GROUPS, Document, inspect
from aura_goblin.editing import (
    Caster,
    Countdown,
    Glow,
    MakeCopy,
    Offset,
    Proposal,
    Resize,
    Visibility,
    WarningColor,
    verify_reexport,
)
from aura_goblin.history import History
from aura_goblin.migrations import FLOOR, TARGET, migrate
from aura_goblin.paladin import judgement_icon, seal_icon, seal_tracker
from aura_goblin.serialization import AuraError, equal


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
    if not re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){1,3}", version):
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
    for paste in (rejuvenation(), seal_tracker(), nested_path.read_text(encoding="ascii").strip()):
        copied = History.start(paste).apply(
            Proposal(base_revision=0, operations=(MakeCopy(op="make_copy"),))
        )
        harness.check_copy(paste, copied.current.paste)
        harness.check_copy(paste, harness.check_import(copied.current.paste))
    print("Verified separate copies import beside the original without matching it")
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
