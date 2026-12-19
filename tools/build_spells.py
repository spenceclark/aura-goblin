"""Generate the spell catalog from the pinned SecretAuraRanks.lua rank families.

The families come from ForeverAuras' bundled rank data, adapted there under CC BY 4.0
from talentsforever.com (see SpellRankData-LICENSE.txt in the addon).
"""

import argparse
import hashlib
import json
import re

from pins import ROOT, SOURCES, source

OUTPUT = ROOT / "src/aura_goblin/packs/spells-fa-1.4.73.json"
FAMILY = re.compile(r"^  \{([\d, ]+)\}, -- ([A-Z][a-z]+) / ([^/\n]+?)(?: / ([^\n]+))?$", re.M)


def generate(fetch: bool) -> str:
    text = source("SecretAuraRanks", fetch).decode("utf-8-sig")
    spells = []
    for ids, player_class, name, variant in FAMILY.findall(text):
        spells.append(
            dict(
                player_class=player_class.upper(),
                name=name.strip(),
                variant=variant.strip() if variant else None,
                ids=[int(i) for i in re.findall(r"\d+", ids)],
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
