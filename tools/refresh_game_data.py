"""Import a FrameCraft index or refresh it from a local Forever client and its hotfixes."""

import argparse
import csv
import gzip
import hashlib
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from aura_goblin import gamedata

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / ".local" / "game-tools"
# GitHub release asset hashes. Review and update both URL and hash to upgrade.
RELEASES = {
    "TACTTool": (
        "https://github.com/wowdev/TACTSharp/releases/download/0.3.0-alpha1/TACTTool-Release-win-x64.zip",
        "bb8e8f8d325e6c64d4c84674a973dfd62b12497a6a299b80ae51581f9fe26be2",
    ),
    "DBC2CSV": (
        "https://github.com/Marlamin/DBC2CSV/releases/download/v1.0.11/Release-win-x64.zip",
        "0cc51c15bdacc4cd4a8e07604d22a813ff04a00be16d4b50cfc975dda5bc0fd1",
    ),
}
TABLES = {"ItemSparse": (1572924, "Display_lang"), "SpellName": (1990283, "Name_lang")}
CLIENT_TABLES = {
    **{k: v[0] for k, v in TABLES.items()},
    "SpellMisc": 1003144,
    "SpellDuration": 1137828,
    "SpellCategories": 1139939,
}
AURA_IS_DEBUFF = 0x04000000  # SpellAttr0, see docs/items.md
NO_AURA_CANCEL = 0x80000000  # SpellAttr0
CANNOT_BE_STOLEN = 0x00000040  # SpellAttr4
BOSS_AURA = 0x40000000  # SpellAttr8
DISPELS: dict[int, gamedata.DispelType] = {
    0: "none",
    1: "Magic",
    2: "Curse",
    3: "Disease",
    4: "Poison",
    9: "Enrage",
}
MECHANIC_BLEED = 15
# SpellAttr15. The neighbouring bits classify spell casts and cooldowns separately.
AURA_ALWAYS_SECRET = 0x02000000
AURA_NEVER_SECRET = 0x04000000

# WoWDBDefs 3a665b45bd8176d572743e7d04a2faf6f18ee8f8, definitions/SpellDuration.dbd.
# The latest DBC2CSV release predates this layout. Match by layout hash, never by build alone.
DURATION_LAYOUT = """

LAYOUT 4FDF0951
$noninline,id$ID<32>
Duration<32>
DurationPerLevel<32>
MaxDuration<32>
DurationPerResource<32>
"""


def tool(name: str) -> Path:
    url, digest = RELEASES[name]
    folder = TOOLS / (name + "-" + digest[:12])
    exe = folder / (name + ".exe")
    if not exe.is_file():
        TOOLS.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory(dir=TOOLS) as tmp:
            archive = Path(tmp) / "release.zip"
            with urllib.request.urlopen(url, timeout=90) as response, archive.open("wb") as out:
                shutil.copyfileobj(response, out)
            if hashlib.sha256(archive.read_bytes()).hexdigest() != digest:
                raise ValueError(f"Release checksum mismatch for {name}")
            unpacked = Path(tmp) / "unpacked"
            with zipfile.ZipFile(archive) as package:
                package.extractall(unpacked)
            if not (unpacked / exe.name).is_file():
                raise ValueError(f"Missing {exe.name} in release")
            unpacked.rename(folder)
    return exe


def client_build(wow: Path) -> tuple[str, str, str]:
    with (wow / ".build.info").open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, delimiter="|")
        headers = [field.partition("!")[0] for field in next(reader)]
        for row in reader:
            fields = dict(zip(headers, row, strict=True))
            if fields["Product"] == "wowf" and fields["Active"] == "1":
                keys = fields["Build Key"], fields["CDN Key"]
                if any(len(k) != 32 or any(c not in "0123456789abcdef" for c in k) for k in keys):
                    raise ValueError("Invalid build or CDN key in .build.info")
                return "wowf " + fields["Version"], *keys
    raise ValueError("No active wowf build in .build.info")


def converter(folder: Path) -> Path:
    exe = tool("DBC2CSV")
    definition = Path("definitions/SpellDuration.dbd")
    if "LAYOUT 4FDF0951" in (exe.parent / definition).read_text(encoding="utf-8-sig"):
        return exe
    # The converter reads definitions beside its executable. Keep the pinned cache unchanged.
    local = shutil.copytree(exe.parent, folder / "converter")
    with (local / definition).open("a", encoding="ascii") as stream:
        stream.write(DURATION_LAYOUT)
    return local / exe.name


def extract(wow: Path, folder: Path, region: str, locale: str) -> str:
    build, build_key, cdn_key = client_build(wow)
    cache = wow / "_forever_" / "Cache" / "ADB" / locale / "DBCache.bin"
    if not cache.is_file():
        raise FileNotFoundError(f"Missing {cache}. Launch the patched client first.")
    files = folder / "list.txt"
    files.write_text(
        "".join(f"{number};{name}.db2\n" for name, number in CLIENT_TABLES.items()),
        encoding="ascii",
    )
    # Each executable may write side files. Keep the working directory out of the client.
    subprocess.run(
        [
            tool("TACTTool"),
            "-p",
            "wowf",
            "-b",
            build_key,
            "-c",
            cdn_key,
            "-r",
            region,
            "-l",
            locale,
            "-d",
            wow,
            "-m",
            "list",
            "-i",
            files,
            "-o",
            folder,
        ],
        check=True,
        cwd=folder,
        timeout=300,
    )
    db2 = [folder / f"{name}.db2" for name in CLIENT_TABLES]
    if not all(path.is_file() for path in db2):
        raise ValueError("All client tables are required")
    subprocess.run([converter(folder), *db2, cache], check=True, cwd=folder, timeout=300)
    for name in CLIENT_TABLES:
        if not (folder / f"{name}.csv").is_file():
            raise ValueError(f"Missing {name}.csv after client extraction")
    if client_build(wow) != (build, build_key, cdn_key):
        raise ValueError("The client changed while extracting. Retry after the patch finishes.")
    return build


def index(path: Path, column: str) -> gamedata.Table:
    """FrameCraft format 1, grouped by normalized name without dropping same-name IDs."""
    records: list[tuple[int, str, str]] = []
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            name = row[column].strip()
            if not row["ID"].isdigit() or not name:
                continue
            key = gamedata.normalize(name)
            if not key or key.split()[0] in {
                "deprecated",
                "test",
                "tests",
                "zzold",
                "zz",
                "unused",
            }:
                continue
            if name.lower().startswith(("monster -", "[ph]")) or any(
                suffix in name.lower() for suffix in ("(old)", "(test)", "(deprecated)")
            ):
                continue
            records.append((int(row["ID"]), key, name))
    rows: gamedata.Table = {}
    for number, key, name in sorted(records):
        rows.setdefault(key, (name, []))[1].append(number)
    return rows


def debuff_ids(path: Path) -> list[int]:
    """The positive flag is evidence. Its absence says nothing about a spell's effects."""
    with path.open(encoding="utf-8-sig", newline="") as source:
        return sorted(
            {
                int(row["SpellID"])
                for row in csv.DictReader(source)
                if int(row["DifficultyID"]) == 0 and int(row["Attributes[0]"]) & AURA_IS_DEBUFF
            }
        )


def aura_secrecy(path: Path) -> dict[int, gamedata.AuraSecrecyFlag]:
    """Only report a flag when the default and all difficulty rows agree."""
    flags: dict[int, set[int]] = {}
    defaults: set[int] = set()
    with path.open(encoding="utf-8-sig", newline="") as source:
        rows = csv.DictReader(source)
        if "Attributes[15]" not in (rows.fieldnames or ()):
            return {}
        for row in rows:
            spell = int(row["SpellID"])
            mask = int(row["Attributes[15]"]) & (AURA_ALWAYS_SECRET | AURA_NEVER_SECRET)
            flags.setdefault(spell, set()).add(mask)
            if int(row["DifficultyID"]) == 0:
                defaults.add(spell)
    levels: dict[int, gamedata.AuraSecrecyFlag] = {
        0: "unmarked",
        AURA_NEVER_SECRET: "NeverSecret",
        AURA_ALWAYS_SECRET: "AlwaysSecret",
    }
    return {
        spell: levels[mask]
        for spell in sorted(defaults)
        if len(flags[spell]) == 1 and (mask := next(iter(flags[spell]))) in levels
    }


def dispel_types(path: Path) -> dict[int, gamedata.DispelType]:
    """Only SpellCategories rows with an unambiguous default give a dispel hint."""
    defaults: set[int] = set()
    values: dict[int, set[gamedata.DispelType | None]] = {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            spell, dispel = int(row["SpellID"]), int(row["DispelType"])
            if int(row["DifficultyID"]) == 0:
                defaults.add(spell)
            # Bleed is a mechanic in Forever. A zero category on such a row
            # doesn't establish the dispel name returned by the client.
            bleed = dispel == 0 and int(row.get("Mechanic", 0)) == MECHANIC_BLEED
            values.setdefault(spell, set()).add(None if bleed else DISPELS.get(dispel))
    return {
        spell: value
        for spell in sorted(defaults)
        if len(values[spell]) == 1 and (value := next(iter(values[spell]))) is not None
    }


def aura_flags(path: Path) -> dict[int, gamedata.AuraFlags]:
    """Intersect only explicit SpellMisc bits. Unset bits give no inverse hint."""
    defaults: set[int] = set()
    shared: dict[int, gamedata.AuraFlags] = {}
    with path.open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            spell = int(row["SpellID"])
            if int(row["DifficultyID"]) == 0:
                defaults.add(spell)
            flags: gamedata.AuraFlags = {}
            if int(row.get("Attributes[8]", 0)) & BOSS_AURA:
                flags["isBossAura"] = True
            attr0 = int(row["Attributes[0]"])
            if not (attr0 & AURA_IS_DEBUFF):
                if attr0 & NO_AURA_CANCEL:
                    flags["CANCELABLE"] = False
                if int(row.get("Attributes[4]", 0)) & CANNOT_BE_STOLEN:
                    flags["isStealable"] = False
            if spell in shared:
                flags = {key: value for key, value in flags.items() if key in shared[spell]}
            shared[spell] = flags
    return {spell: shared[spell] for spell in sorted(defaults) if shared[spell]}


def spell_durations(folder: Path) -> dict[int, gamedata.DurationMs]:
    """Join by DurationIndex, retaining only unambiguous fixed values as milliseconds."""
    durations: dict[int, gamedata.DurationMs | None] = {}
    with (folder / "SpellDuration.csv").open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            index = int(row["ID"])
            if index in durations:
                raise ValueError("Duplicate SpellDuration ID")
            base = int(row["Duration"])
            if (
                int(row["MaxDuration"]) != base
                or int(row.get("DurationPerLevel", 0))
                or int(row.get("DurationPerResource", 0))
            ):
                durations[index] = "variable"
            elif base == -1:
                durations[index] = "indefinite"
            elif base >= 0:
                durations[index] = base or None
            else:
                raise ValueError("Invalid SpellDuration duration")

    # Difficulty and PvP overrides may disagree with the default spell.
    result: dict[int, gamedata.DurationMs] = {}
    variants: dict[int, set[int]] = {}
    defaults: dict[int, int] = {}
    with (folder / "SpellMisc.csv").open(encoding="utf-8-sig", newline="") as source:
        for row in csv.DictReader(source):
            spell, index = int(row["SpellID"]), int(row["DurationIndex"])
            if int(row["DifficultyID"]) == 0:
                if spell in defaults:
                    raise ValueError("Duplicate default SpellMisc row")
                defaults[spell] = index
            else:
                variants.setdefault(spell, set()).add(index)
            if pvp := int(row.get("PvPDurationIndex", 0)):
                variants.setdefault(spell, set()).add(pvp)
            if float(row.get("MinDuration", 0)) > 0:
                variants.setdefault(spell, set()).add(0)
    for spell, index in defaults.items():
        if not index:
            continue
        if index not in durations:
            raise ValueError(f"Missing SpellDuration row {index}")
        value = durations[index]
        if value is not None:
            if any(durations.get(other) != value for other in variants.get(spell, ())):
                value = "variable"
            result[spell] = value
    if not result:
        raise ValueError("No spell durations found")
    return result


def attributes(folder: Path) -> dict[str, object]:
    result: dict[str, object] = {}
    if (folder / "SpellMisc.csv").is_file():
        result["debuff_ids"] = debuff_ids(folder / "SpellMisc.csv")
        if flags := aura_secrecy(folder / "SpellMisc.csv"):
            result["spell_aura_secrecy"] = flags
        if hints := aura_flags(folder / "SpellMisc.csv"):
            result["spell_aura_flags"] = hints
    if (folder / "SpellCategories.csv").is_file():
        result["spell_dispel_types"] = dispel_types(folder / "SpellCategories.csv")
    if (folder / "SpellDuration.csv").is_file():
        result["spell_durations_ms"] = spell_durations(folder)
    return result


def build(folder: Path, version: str, target: Path) -> None:
    items, spells = [index(folder / f"{name}.csv", column) for name, (_, column) in TABLES.items()]
    data = dict(format=1, build=version, items=items, spells=spells, **attributes(folder))
    target.write_bytes(gzip.compress(json.dumps(data, separators=(",", ":")).encode(), mtime=0))


def refresh(args: argparse.Namespace) -> None:
    target = args.output.resolve()
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        folder = Path(tmp)
        staged = folder / "gamedata.json.gz"
        if args.from_framecraft:
            shutil.copyfile(args.from_framecraft, staged)
            if args.with_attributes:
                original = gamedata.read(staged)
                version = extract(args.wow.resolve(), folder, args.region, args.locale)
                if version != original.build:
                    raise ValueError("Client and FrameCraft builds differ. Run a full refresh.")
                payload = json.loads(gzip.decompress(staged.read_bytes()))
                payload.pop("spell_aura_secrecy", None)
                payload.pop("spell_aura_flags", None)
                payload.pop("spell_dispel_types", None)
                payload.update(attributes(folder))
                staged.write_bytes(gzip.compress(json.dumps(payload).encode(), mtime=0))
        elif args.csv:
            if not args.build:
                raise ValueError("Specify --build for pre-extracted CSV files")
            build(args.csv, args.build, staged)
        else:
            version = extract(args.wow.resolve(), folder, args.region, args.locale)
            build(folder, version, staged)
        data = gamedata.read(staged)
        counts = len(data.items.ids), len(data.spells.ids)
        if min(counts) < 10000:
            raise ValueError(
                f"Refusing a partial client index ({counts}). Existing data unchanged."
            )
        os.replace(staged, target)
        print(
            f"{data.build} {data.release} | {counts[0]} item IDs, {counts[1]} spell IDs | {target}"
        )
        fixed = sum(isinstance(hit.duration_ms, int) for hit in data.spells.ids.values())
        marked = sum(hit.aura_secrecy_flag == "NeverSecret" for hit in data.spells.ids.values())
        print(f"{fixed} spells with fixed base durations, {marked} with the NeverSecret aura flag.")
        print("Restart AuraGoblin to use this snapshot.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--from-framecraft", type=Path, metavar="GAMEDATA.JSON.GZ")
    parser.add_argument(
        "--with-attributes",
        action="store_true",
        help="Add matching local spell flags and durations to a FrameCraft import",
    )
    group.add_argument(
        "--csv", type=Path, help="Directory containing ItemSparse.csv and SpellName.csv"
    )
    group.add_argument(
        "--wow", type=Path, default=Path(os.getenv("WOW_ROOT", r"D:\Blizzard\World of Warcraft"))
    )
    group.add_argument(
        "--install-tools", action="store_true", help="Cache verified Windows x64 releases only"
    )
    parser.add_argument("--output", type=Path, default=ROOT / gamedata.DEFAULT)
    parser.add_argument("--build", help="Build label for --csv")
    parser.add_argument("--region", default="eu")
    parser.add_argument("--locale", default="enUS")
    args = parser.parse_args()
    if args.with_attributes and not args.from_framecraft:
        parser.error("--with-attributes requires --from-framecraft")
    if args.install_tools:
        for name in RELEASES:
            print(tool(name))
    else:
        refresh(args)


if __name__ == "__main__":
    main()
