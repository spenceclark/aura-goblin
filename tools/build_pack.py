"""Generate the M1 release manifest without loading any Lua or importing the runtime."""

import argparse
import hashlib
import json

from build_spells import rank_families
from pins import ADDON, ROOT, SOURCES, source

OUTPUT = ROOT / "src/aura_goblin/packs/fa-1.4.73-m1.json"
FAMILIES = {
    "Command": 20375,
    "Fury": 20163,
    "Justice": 20164,
    "Light": 20165,
    "Righteousness": 20154,
    "Wisdom": 20166,
    "the Crusader": 21082,
}


def generate(fetch: bool) -> str:
    files = {
        name: source(name, fetch).decode("utf-8-sig")
        for name in SOURCES
        if not name.startswith("Lib")
    }

    families = {}
    for ids, player_class, name, _ in rank_families(files["SecretAuraRanks"]):
        families.setdefault((player_class, name), ids)
    ranks = {name: families["Druid", name] for name in ("Moonfire", "Rejuvenation")}
    judgements = {}
    data = files["SpellNameData"]
    for name, seed in FAMILIES.items():
        key = "Seal of " + name
        ranks[key] = families["Paladin", key]
        if seed not in ranks[key]:
            raise ValueError(f"Review seal seed for {name}")
        key = "Judgement of " + name
        values = data.split('["' + key + '"] = {', 1)[1].split("}", 1)[0]
        judgements[key] = [int(i) for i in values.split(",")]
    build = int(data.split('spellNameDataBuild = "', 1)[1].split('"', 1)[0])
    defaults = {}
    body = files["Icon"].split("local default = {", 1)[1].split("};", 1)[0]
    for line in body.splitlines():
        if line.startswith("  "):
            key, _, value = line[2:].removesuffix(",").partition(" = ")
            if key.isidentifier() and value in ("true", "false"):
                defaults[key] = value
    recipes = {
        "druid": ("Rejuvenation", "DRUID", "player", "m1-druid.txt"),
        "moonfire": ("Moonfire", "DRUID", "target", "m1-moonfire.txt"),
        "seal": ("Active seal", "PALADIN", "player", "paladin-seals.txt"),
        "judgement": ("Judgement", "PALADIN", "target", "m1-judgement.txt"),
    }
    rules = {
        "FA.WIRE": (
            "Transmission",
            "Use printable v2 exports with supported schemas and intact display links.",
        ),
        "FA.ICON": (
            "BlizzardAuraDisplay",
            "Edit one of the four supported standalone Modern icons. Groups can be inspected.",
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
    data = dict(
        release="fa-1.4.73-m1",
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
        templates={
            key: dict(
                name=name,
                player_class=cls,
                unit=unit,
                filter="HELPFUL" if unit == "player" else "HARMFUL",
                fixture="examples/" + example,
            )
            for key, (name, cls, unit, example) in recipes.items()
        },
        ranks=ranks,
        seal_seeds=FAMILIES,
        judgements=judgements,
        icon_defaults={key: value == "true" for key, value in defaults.items()},
        evidence=[
            "tools/reference.lua",
            "tests/test_modes.py",
            "tests/test_diagnostics.py",
            "PLAN.md",
        ],
    )
    raw = json.dumps(data, sort_keys=True).encode()
    data["id"] = data["release"] + "-" + hashlib.sha256(raw).hexdigest()[:12]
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
