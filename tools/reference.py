"""Run manually or in CI. Load only digest-checked upstream code and local test stubs."""

import argparse
import hashlib
import re
import secrets
import urllib.request
from pathlib import Path

from lupa.lua51 import LuaRuntime

from aura_goblin.candidate import rejuvenation
from aura_goblin.codec import ALPHABET, MAX_PASTE, encode
from aura_goblin.document import GROUPS, Document, inspect
from aura_goblin.paladin import seal_tracker
from aura_goblin.serialization import AuraError, equal

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".reference"
FIXTURES = ROOT / "tests" / "fixtures"
EXAMPLES = ROOT / "examples"
BASE = "https://raw.githubusercontent.com/"
ADDON = "neroxrw/foreverauras/226154c38d9f4e5452b743520041548a2255e620/ForeverAuras"
SOURCES = {
    "LibSerialize": (
        "rossnichols/LibSerialize/aa6e50dddad28f8dfa6c27c9b1e15ae40262b4a5",
        "5aa318ac8f511094a0e0f6437941754528a109fe4c3c307433b7451b3ccf8b4a",
    ),
    "LibDeflate": (
        "SafeteeWoW/LibDeflate/6831edcaa915154e7769d622e0de72ee5d25a882",
        "76f2114e527c2be1ac5cf768a68084946a3e19f63592834640020b7c9b5a450f",
    ),
    "Transmission": (ADDON, "a0a8d4953d3633edca50df433c4780fe65b3403d17bfb60f428215bf1afb518b"),
    "SecretAuraRanks": (ADDON, "60fa01d80668064fcb64784ef5e7d1e737bb2e938d187d1ae73e84db6f71cbec"),
    "SpellNameData": (ADDON, "1b58f3c4dc7212f2196d2b9578b05dc5fbc5eb2ed5fa492862672155d68f6213"),
    "BlizzardAuraDisplay": (
        ADDON,
        "9f1b217344999bd370a8fc3065c847a026163228d7c19d41cc9c3a8de8847df7",
    ),
    "SecretAuraAppearance": (
        ADDON,
        "76e2893f1ff857b483cd6f2d67f5efa1c8a42f64cdc4ede08bd1b9eeffdf598e",
    ),
    "SecretAuraSingle": (ADDON, "30549d78b3e3c17f24bc9d22e68922218dce35f781205b69b8ac032fb69576af"),
    "SecretAuraConditions": (
        ADDON,
        "3a88d868bb22a866268b4118b5d5afdbf0211114efd44636cbd3fdd5a4135ad1",
    ),
}


def source(name: str, fetch: bool) -> bytes:
    repo, digest = SOURCES[name]
    path = CACHE / f"{name}.lua"
    if fetch:
        with urllib.request.urlopen(f"{BASE}{repo}/{path.name}", timeout=30) as response:
            data = response.read()
    else:
        data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise RuntimeError(f"Unexpected digest for {path.name}")
    if fetch:
        CACHE.mkdir(exist_ok=True)
        path.write_bytes(data)
    return data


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
    args = parser.parse_args()
    if args.verify and (args.fetch or args.generate):
        parser.error("Run --verify separately from downloading or generating fixtures.")
    files = {name: source(name, args.fetch) for name in SOURCES}
    lua = LuaRuntime(unpack_returned_tuples=True)
    libraries = lua.table()
    for name in ("LibSerialize", "LibDeflate"):
        libraries[name] = lua.execute(files.pop(name), name=name)
    harness = lua.execute(Path(__file__).with_name("reference.lua").read_bytes(), libraries)
    for name, code in files.items():
        lua.execute(code, "ForeverAuras", harness.private, name=name)
    if args.verify:
        for index, path in enumerate(args.verify, 1):
            try:
                document, generated = check_export(path)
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


if __name__ == "__main__":
    main()
