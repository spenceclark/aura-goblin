"""Generate the M1 release manifest without loading any Lua or importing the runtime."""

import argparse
import hashlib
import json

from build_spells import rank_families
from pins import ADDON, ROOT, SOURCES, source

OUTPUT = ROOT / "src/aura_goblin/packs/fa-1.4.73-m1.json"


def presets(files: dict[str, str]):
    """Resolve the reviewed links and starters against the pinned FA catalogues."""
    entries = json.loads((ROOT / "tools/aura_presets.json").read_bytes())
    if entries["default_preset"] not in entries["templates"]:
        raise ValueError("Unknown default preset")
    families = {
        "/".join(part for part in (cls.lower(), name, variant) if part): (cls.upper(), ids)
        for ids, cls, name, variant in rank_families(files["SecretAuraRanks"])
    }
    for key, seed in entries["rank_seeds"].items():
        if seed not in families[key][1]:
            raise ValueError(f"Review the rank seed for {key}")
    known_names: set[str] = set()
    for key, group in entries["effects"].items():
        if key not in families or len(group["names"]) != len(set(group["names"])):
            raise ValueError(f"Review effect names for {key}")
        names = {}
        for name in group["names"]:
            if name in known_names or name.isdecimal() or name == "any":
                raise ValueError(f"Ambiguous effect identifier for {key}")
            known_names.add(name)
            _, sep, tail = files["SpellNameData"].partition(f'["{name}"] = {{')
            if not sep:
                raise ValueError(f"No pinned spell name data for {name}")
            values = tail.partition("}")[0]
            ids = [int(i) for i in values.split(",")]
            if set(ids).intersection(families[key][1]):
                raise ValueError(f"An effect for {key} includes the cast ID")
            names[name] = ids
        group["names"] = names
    for row in entries["templates"].values():
        spell = row.setdefault("spell", None)
        keys = row.setdefault("families", [])
        if bool(spell) == bool(keys) or len(keys) != len(set(keys)):
            raise ValueError("Choose one spell or a list of distinct rank families")
        if any(key in entries["effects"] for key in keys):
            raise ValueError("A mapped cast needs its named effects")
        if spell in entries["effects"] and any(
            row[k] != entries["effects"][spell][k] for k in ("unit", "filter")
        ):
            raise ValueError(f"Preset has the wrong unit or aura type for {spell}")
        classes = {families[key][0] for key in ([spell] if spell else keys)}
        row["player_class"] = classes.pop() if len(classes) == 1 else None
    for group in entries["groups"].values():
        for member in group["members"]:
            if member["preset"] not in entries["templates"]:
                raise ValueError("Group uses an unknown preset")
    return entries


def generate(fetch: bool) -> str:
    files = {
        name: source(name, fetch).decode("utf-8-sig")
        for name in SOURCES
        if not name.startswith("Lib")
    }

    data = files["SpellNameData"]
    build = int(data.split('spellNameDataBuild = "', 1)[1].split('"', 1)[0])
    defaults: dict[str, str] = {}
    body = files["Icon"].split("local default = {", 1)[1].split("};", 1)[0]
    for line in body.splitlines():
        if line.startswith("  "):
            key, _, value = line[2:].removesuffix(",").partition(" = ")
            if key.isidentifier() and value in ("true", "false"):
                defaults[key] = value
    rules = {
        "FA.WIRE": (
            "Transmission",
            "Use printable v2 exports with supported schemas and intact display links.",
        ),
        "FA.ICON": (
            "BlizzardAuraDisplay",
            "Validate the Modern trigger, filters and display layout before editing.",
        ),
        "FA.CASTER": (
            "BlizzardAuraDisplay",
            "Target debuffs allow your casts or any caster. Each icon shows one match.",
        ),
        "FA.MISSING": (
            "SecretAuraSingle",
            "Show while active, only while missing, or grey when missing. Missing effects have no timer.",
        ),
        "FA.TIMER": (
            "SecretAuraConditions",
            "Use a countdown or glow below a threshold. A timed sound is unavailable.",
        ),
        "LUA.TRIGGER": (
            "GenericTrigger",
            "Custom logic may change when the icon appears or what it tracks.",
        ),
        "LUA.ACTION": (
            "ForeverAuras",
            "Custom actions or messages can run when the aura loads, appears or ends.",
        ),
        "LUA.TEXT": ("SubText", "Custom text computes what the display shows."),
        "LUA.CONDITION": ("Conditions", "Custom checks or responses can change display behaviour."),
        "LUA.ANIMATION": (
            "Animations",
            "Custom animation functions control movement or appearance.",
        ),
        "LUA.LAYOUT": (
            "DynamicGroup",
            "Custom layout logic controls grouping, sorting or placement.",
        ),
        "LUA.ANCHOR": ("RegionPrototype", "A custom anchor computes where the display appears."),
    }
    release = "fa-1.4.73-m1"
    data = dict(
        release=release,
        addon="1.4.73",
        accepted=["1.4.73", "1.4.74"],
        interface=16001,
        schema=94,
        commit=ADDON.split("/")[2],
        spell_build=build,
        transmissions=[1421, 2000],
        sources={
            name: dict(path=repo.split("/", 3)[3] + "/" + name + ".lua", sha256=digest)
            for name, (repo, digest) in SOURCES.items()
            if name in files
        },
        rules={key: dict(source=src, guidance=note) for key, (src, note) in rules.items()},
        **presets(files),
        icon_defaults={key: value == "true" for key, value in defaults.items()},
        evidence=[
            "tools/reference.lua",
            "tests/test_modes.py",
            "tests/test_diagnostics.py",
            "PLAN.md",
        ],
    )
    raw = json.dumps(data, sort_keys=True).encode()
    data["id"] = release + "-" + hashlib.sha256(raw).hexdigest()[:12]
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rendered = generate(args.fetch)
    if args.check:
        if OUTPUT.read_text(encoding="utf-8") != rendered:
            raise SystemExit("Pack drift. Regenerate and review before updating.")
    else:
        OUTPUT.parent.mkdir(exist_ok=True)
        OUTPUT.write_text(rendered, encoding="utf-8", newline="\n")
    print(json.loads(rendered)["id"])
