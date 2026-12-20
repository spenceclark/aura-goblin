"""Generate the spell catalog from the pinned SecretAuraRanks.lua rank families.

The families come from ForeverAuras' bundled rank data, adapted there under CC BY 4.0
from talentsforever.com (see SpellRankData-LICENSE.txt in the addon).
"""

import argparse
import hashlib
import json

from pins import ROOT, SOURCES, source

OUTPUT = ROOT / "src/aura_goblin/packs/spells-fa-1.4.73.json"


def rank_families(text: str):
    for line in text.splitlines():
        if not line.startswith("  {") or "}, -- " not in line:
            continue
        ids, description = line[3:].split("}, -- ", 1)
        player_class, _, label = description.partition(" / ")
        name, _, variant = label.partition(" / ")
        if not name or not player_class.istitle():
            raise ValueError(f"Review rank family {description}")
        yield [int(i) for i in ids.split(",")], player_class, name, variant


def generate(fetch: bool) -> str:
    text = source("SecretAuraRanks", fetch).decode("utf-8-sig")
    spells = []
    for ids, player_class, name, variant in rank_families(text):
        spells.append(
            dict(
                player_class=player_class.upper(),
                name=name.strip(),
                variant=variant.strip() if variant else None,
                ids=ids,
            )
        )
    if len(spells) < 500:
        raise ValueError("Review the rank family extraction.")
    data = dict(
        source="SecretAuraRanks",
        sha256=SOURCES["SecretAuraRanks"][1],
        licence="Rank data adapted by ForeverAuras under CC BY 4.0 from talentsforever.com.",
        spells=spells,
    )
    raw = json.dumps(data, sort_keys=True).encode()
    data["id"] = "spells-" + hashlib.sha256(raw).hexdigest()[:12]
    return json.dumps(data, indent=1, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--fetch", action="store_true")
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    rendered = generate(args.fetch)
    if args.check:
        if OUTPUT.read_text(encoding="utf-8") != rendered:
            raise SystemExit("Spell catalog drift. Regenerate and review before updating.")
    else:
        OUTPUT.write_text(rendered, encoding="utf-8", newline="\n")
    print(json.loads(rendered)["id"], len(json.loads(rendered)["spells"]))
