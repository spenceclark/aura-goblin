"""Pinned spell rank families and the any-spell buff or debuff icon.

The catalog comes from ForeverAuras' bundled SecretAuraRanks.lua (tools/build_spells.py).
Only the pinned families define ranks. A client lookup supplies an exact ID.
"""

import hashlib
import json
from functools import cache
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from . import gamedata
from .candidate import expiry_icon
from .compatibility import PACK
from .paladin import judgement_icon
from .serialization import AuraError
from .validation import AuraType, DesignError, catalogue_words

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


def exact_label(number: int, *, fallback: str = "Spell") -> str:
    hit = gamedata.current().spells.ids.get(number)
    return f"{hit.name} (spell {number})" if hit else f"{fallback} {number}"


def aura_label(ids: tuple[int, ...]) -> str:
    """Describe just the IDs in the trigger. A shared name does not imply rank coverage."""
    first_id, *others = check_ids(ids)
    if known := family(ids):
        return known.label
    if not others:
        return exact_label(first_id, fallback="spell")
    shown = ", ".join(str(i) for i in ids[:3]) + (" and more" if len(ids) > 3 else "")
    spells = gamedata.current().spells.ids
    first = spells.get(first_id)
    if first and all(i in spells and spells[i].name == first.name for i in others):
        return f"{first.name} (spells {shown})"
    return f"spell {shown}"


def requires_debuff(ids: tuple[int, ...]) -> bool:
    spells = gamedata.current().spells.ids
    return bool(ids) and all(number in spells and spells[number].debuff for number in ids)


def checked_aura_type(ids: tuple[int, ...], requested: AuraType | None) -> AuraType | None:
    """Use positive client evidence only. Missing flags do not imply a buff."""
    if requires_debuff(ids):
        if requested == "buff":
            raise DesignError("The client flags this aura as a debuff. Choose the debuff filter.")
        return "debuff"
    return requested


def spell_icon(
    spell: str | None,
    spell_id: int | None,
    *,
    target: bool,
    own_only: bool,
    aura_type: AuraType | None = None,
) -> str:
    """A Modern aura icon for a chosen spell, unit and buff or debuff filter."""
    if (spell is None) == (spell_id is None):
        raise AuraError("Choose a spell from the list or type one spell ID.")
    if spell is not None:
        if spell in AURA_RECIPES:
            if not target or aura_type == "buff":
                raise AuraError("Choose a target debuff or the spell cooldown for Judgement.")
            return judgement_icon(own=own_only)
        chosen = by_key().get(spell)
        if chosen is None:
            raise AuraError("Unknown spell. Choose one from the list.")
        if len(chosen.ids) > MAX_IDS:
            raise AuraError("This spell has too many ranks to track in one icon.")
        return expiry_icon(
            chosen.label,
            chosen.player_class,
            chosen.ids,
            own_only=own_only,
            target=target,
            aura_type=checked_aura_type(chosen.ids, aura_type),
        )
    assert spell_id is not None
    ids = check_ids((spell_id,))
    known = family(ids)
    name = known.label if known else exact_label(spell_id)
    return expiry_icon(
        name,
        None,
        ids,
        own_only=own_only,
        target=target,
        aura_type=checked_aura_type(ids, aura_type),
    )


@cache
def _names() -> tuple[tuple[str, Spell], ...]:
    return tuple(
        sorted(((catalogue_words(s.name), s) for s in catalog().spells), key=lambda x: -len(x[0]))
    )


def named(spell: Spell, text: str) -> bool:
    """Whether the spell's whole name appears in the text."""
    return catalogue_words(spell.name) in catalogue_words(text)


def find(text: str, limit: int = 6) -> list[Spell]:
    """Catalog spells whose whole name appears in the player's words, longest names first.

    A name inside a longer matched name (Fortitude in Prayer of Fortitude) is dropped.
    """
    words = catalogue_words(text)
    found: list[Spell] = []
    taken: list[str] = []
    for name, spell in _names():
        if name in words and not any(name in longer for longer in taken if longer != name):
            found.append(spell)
            taken.append(name)
    if found:
        return found[:limit]
    # No whole name: offer spells sharing a distinctive word, so the model can ask which.
    for word in sorted(dict.fromkeys(words.split()), key=len, reverse=True):
        if len(word) < 5:
            continue
        for name, spell in _names():
            if f" {word} " in name and spell not in found:
                found.append(spell)
        if found:
            break
    return found[:limit]


# Cast keys whose resulting effect needs a dedicated pinned recipe.
AURA_RECIPES: dict[str, Literal["judgement"]] = {"paladin/Judgement": "judgement"}


def effect_names(spell: str) -> tuple[str, ...]:
    """Only reviewed aura filters linked to the cast, never arbitrary same-name IDs."""
    return tuple(PACK.judgements) if AURA_RECIPES.get(spell) == "judgement" else ()


def resolve(key: str) -> tuple[str, str | None, tuple[int, ...]]:
    """Label, class and IDs for a catalog key or an exact "id/<spell ID>" key."""
    if key.startswith("id/"):
        number = key[3:]
        if not number.isdigit() or number != str(int(number)):
            raise AuraError("Unknown spell. Choose one from the list.")
        ids = check_ids((int(number),))
        known = family(ids)
        return (known.label if known else exact_label(ids[0])), None, ids
    chosen = by_key().get(key)
    if chosen is None:
        raise AuraError("Unknown spell. Choose one from the list.")
    return chosen.label, chosen.player_class, chosen.ids


def typed_ids(text: str) -> list[int]:
    """Whole numbers of 4 to 10 digits offered as possible exact IDs."""
    found: list[int] = []
    numeric = "".join(c if c in "0123456789." else " " for c in text)
    for number in numeric.split():
        number = number.removesuffix(".")
        if not (4 <= len(number) <= 10 and number.isdecimal()):
            continue
        value = int(number)
        if 0 < value <= MAX_SPELL_ID and value not in found:
            found.append(value)
    return found[:3]
