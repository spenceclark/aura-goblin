"""Pinned spell rank families and the any-spell buff or debuff icon.

The catalog comes from ForeverAuras' bundled SecretAuraRanks.lua (tools/build_spells.py).
Spell IDs are chosen by the player from this list or typed exactly; never by the model.
"""

import hashlib
import json
import re
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .candidate import expiry_icon
from .serialization import AuraError

MAX_IDS = 64
MAX_SPELL_ID = 2147483646
CLASSES = (
    "DRUID",
    "HUNTER",
    "MAGE",
    "PALADIN",
    "PRIEST",
    "ROGUE",
    "SHAMAN",
    "WARLOCK",
    "WARRIOR",
)


class Spell(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    player_class: Literal[
        "DRUID", "HUNTER", "MAGE", "PALADIN", "PRIEST", "ROGUE", "SHAMAN", "WARLOCK", "WARRIOR"
    ]
    name: str = Field(min_length=1, max_length=80)
    variant: str | None = Field(default=None, max_length=80)
    ids: tuple[int, ...] = Field(min_length=1, max_length=256)

    @property
    def key(self) -> str:
        parts = (self.player_class.lower(), self.name, self.variant)
        return "/".join(part for part in parts if part)

    @property
    def label(self) -> str:
        return self.name + (f" ({self.variant})" if self.variant else "")


class Catalog(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    id: str
    source: str
    sha256: str
    licence: str
    spells: tuple[Spell, ...]


@cache
def catalog() -> Catalog:
    path = Path(__file__).with_name("packs") / "spells-fa-1.4.73.json"
    data = Catalog.model_validate_json(path.read_bytes())
    raw = json.dumps(data.model_dump(exclude={"id"}), sort_keys=True).encode()
    if data.id != "spells-" + hashlib.sha256(raw).hexdigest()[:12]:
        raise RuntimeError("Spell catalog verification failed.")
    return data


@cache
def by_key() -> dict[str, Spell]:
    return {spell.key: spell for spell in catalog().spells}


def family(ids: tuple[int, ...]) -> Spell | None:
    """The catalog spell whose rank family is exactly these IDs, if any."""
    wanted = set(ids)
    for spell in catalog().spells:
        if set(spell.ids) == wanted:
            return spell
    return None


def containing(spell_id: int) -> Spell | None:
    """The one catalog spell listing this ID among its ranks, if exactly one does."""
    found = [spell for spell in catalog().spells if spell_id in spell.ids]
    return found[0] if len(found) == 1 else None


def check_ids(ids: tuple[int, ...]) -> tuple[int, ...]:
    if not 0 < len(ids) <= MAX_IDS or len(set(ids)) != len(ids):
        raise AuraError(f"Track 1 to {MAX_IDS} distinct spell IDs.")
    if any(not 0 < i <= MAX_SPELL_ID for i in ids):
        raise AuraError("Spell IDs are positive whole numbers.")
    return ids


def spell_icon(
    spell: str | None,
    spell_id: int | None,
    *,
    target: bool,
    own_only: bool,
) -> str:
    """A tested Modern buff (yourself) or debuff (your target) icon for a chosen spell."""
    if (spell is None) == (spell_id is None):
        raise AuraError("Choose a spell from the list or type one spell ID.")
    if spell is not None:
        chosen = by_key().get(spell)
        if chosen is None:
            raise AuraError("Unknown spell. Choose one from the list.")
        if len(chosen.ids) > MAX_IDS:
            raise AuraError("This spell has too many ranks to track in one icon.")
        return expiry_icon(
            chosen.label, chosen.player_class, chosen.ids, own_only=own_only, target=target
        )
    assert spell_id is not None
    ids = check_ids((spell_id,))
    known = family(ids)
    name = known.label if known else f"Spell {spell_id}"
    return expiry_icon(name, None, ids, own_only=own_only, target=target)


def _words(text: str) -> str:
    return " " + " ".join(re.findall(r"[a-z0-9']+", text.lower().replace("’", "'"))) + " "


@cache
def _names() -> tuple[tuple[str, Spell], ...]:
    return tuple(sorted(((_words(s.name), s) for s in catalog().spells), key=lambda x: -len(x[0])))


def named(spell: Spell, text: str) -> bool:
    """Whether the spell's whole name appears in the text."""
    return _words(spell.name) in _words(text)


def find(text: str, limit: int = 6) -> list[Spell]:
    """Catalog spells whose whole name appears in the player's words, longest names first.

    A name inside a longer matched name (Fortitude in Prayer of Fortitude) is dropped.
    """
    words = _words(text)
    found: list[Spell] = []
    taken: list[str] = []
    for name, spell in _names():
        if name in words and not any(name in longer for longer in taken if longer != name):
            found.append(spell)
            taken.append(name)
    if found:
        return found[:limit]
    # No whole name: offer spells sharing a distinctive word, so the model can ask which.
    for word in sorted(set(words.split()) - _COMMON, key=len, reverse=True):
        if len(word) < 5:
            continue
        for name, spell in _names():
            if f" {word} " in name and spell not in found:
                found.append(spell)
    return found[:limit]


_COMMON = frozenset(
    [
        "aura",
        "auras",
        "blessing",
        "greater",
        "shield",
        "track",
        "tracker",
        "show",
        "icon",
        "buff",
        "debuff",
        "target",
        "glow",
        "seconds",
        "below",
        "above",
        "when",
        "about",
        "drops",
        "spell",
        "spells",
        "their",
        "there",
        "where",
        "which",
        "would",
        "could",
        "should",
        "please",
        "player",
        "paladin",
        "druid",
        "priest",
        "mage",
        "rogue",
        "hunter",
        "shaman",
        "warlock",
        "trinket",
        "proc",
        "procs",
        "warrior",
        "missing",
        "active",
        "timer",
        "while",
    ]
)


def resolve(key: str) -> tuple[str, str | None, tuple[int, ...]]:
    """Label, class and IDs for a catalog key or an exact "id/<spell ID>" key."""
    if key.startswith("id/"):
        number = key[3:]
        if not number.isdigit() or number != str(int(number)):
            raise AuraError("Unknown spell. Choose one from the list.")
        ids = check_ids((int(number),))
        known = family(ids)
        return (known.label if known else f"Spell {ids[0]}"), None, ids
    chosen = by_key().get(key)
    if chosen is None:
        raise AuraError("Unknown spell. Choose one from the list.")
    return chosen.label, chosen.player_class, chosen.ids


def typed_ids(text: str) -> list[int]:
    """Spell IDs the player typed: whole numbers of 4 to 10 digits, so sizes and seconds never count."""
    found: list[int] = []
    for number in re.findall(r"(?<![\d.])\d{4,10}(?![\d.])", text):
        value = int(number)
        if 0 < value <= MAX_SPELL_ID and value not in found:
            found.append(value)
    return found[:3]
