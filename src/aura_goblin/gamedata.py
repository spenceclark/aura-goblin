"""Read FrameCraft's local client index. No downloads, game files or credentials at runtime."""

import gzip
import hashlib
import json
import os
from collections.abc import Iterable
from dataclasses import dataclass, field
from difflib import get_close_matches
from functools import cache
from itertools import zip_longest
from pathlib import Path
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

from .validation import catalogue_words

DEFAULT = Path(".local/gamedata.json.gz")
type Kind = Literal["item", "spell"]
type SearchKind = Literal["item", "spell", "both"]
type Table = dict[str, tuple[str, list[int]]]
type DurationKind = Literal["indefinite", "variable"]
type AuraSecrecyFlag = Literal["NeverSecret", "AlwaysSecret", "unmarked"]
type DispelType = Literal["Magic", "Curse", "Disease", "Poison", "Bleed", "Enrage", "none"]
type AuraFlags = dict[Literal["isBossAura", "isStealable", "CANCELABLE"], bool]
type DurationMs = Annotated[int, Field(gt=0, le=2147483647)] | DurationKind


class Export(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    format: Literal[1]
    build: str
    items: Table
    spells: Table
    debuff_ids: list[int] = Field(default_factory=list[int])
    spell_durations_ms: dict[int, DurationMs] = Field(default_factory=dict[int, DurationMs])
    spell_aura_secrecy: dict[int, AuraSecrecyFlag] = Field(
        default_factory=dict[int, AuraSecrecyFlag]
    )
    spell_dispel_types: dict[int, DispelType] = Field(default_factory=dict[int, DispelType])
    spell_aura_flags: dict[int, AuraFlags] = Field(default_factory=dict[int, AuraFlags])


def normalize(text: str) -> str:
    return catalogue_words(text.replace("'", "").replace("’", "")).strip()


def _singular(word: str) -> str:
    return word.removesuffix("s") if len(word) > 3 else word


def _item_suggestions(names: Iterable[str], parts: list[str]) -> list[str]:
    """Match a contiguous phrase with simple plurals and at most one changed ending."""
    terms = [_singular(part) for part in parts]
    prefixes = [term[:4] for term in terms]
    ranked: list[tuple[int, int, int, str]] = []
    for name in names:
        if not all(prefix in name for prefix in prefixes):
            continue
        words = [_singular(word) for word in name.split()]
        for start in range(len(words) - len(terms) + 1):
            changed = [(a, b) for a, b in zip(terms, words[start:], strict=False) if a != b]
            if changed:
                # Require another matching word and at least four shared letters.
                if len(terms) < 2 or len(changed) > 1:
                    continue
                a, b = changed[0]
                shared = max(4, len(a) - 3, len(b) - 3)
                if not (a.isalpha() and b.isalpha() and a[:shared] == b[:shared]):
                    continue
            ranked.append((len(words), len(changed), len(name), name))
            break
    return [name for *_, name in sorted(ranked)]


@dataclass(frozen=True)
class Hit:
    kind: Kind
    name: str
    id: int
    debuff: bool = False
    duration_ms: DurationMs | None = None
    aura_secrecy_flag: AuraSecrecyFlag | None = None
    dispel_type: DispelType | None = None
    aura_flags: AuraFlags | None = field(default=None, hash=False)

    @property
    def duration_seconds(self) -> float | DurationKind | None:
        if isinstance(self.duration_ms, int):
            return self.duration_ms / 1000
        return self.duration_ms

    def record(self) -> dict[str, object]:
        if self.kind == "item":
            return {"item_id": self.id, "name": self.name}
        seconds = self.duration_seconds
        return {
            "spell": f"id/{self.id}",
            "name": self.name,
            **({"aura_type": "debuff"} if self.debuff else {}),
            **({"aura_secrecy_flag": self.aura_secrecy_flag} if self.aura_secrecy_flag else {}),
            **({"dispel_type": self.dispel_type} if self.dispel_type else {}),
            **({"aura_flags": self.aura_flags.copy()} if self.aura_flags else {}),
            **({"base_duration_seconds": seconds} if isinstance(seconds, float) else {}),
            **({"duration_kind": seconds} if isinstance(seconds, str) else {}),
        }


class Index:
    def __init__(
        self,
        kind: Kind,
        rows: Table,
        debuffs: frozenset[int] = frozenset(),
        durations: dict[int, DurationMs] | None = None,
        secrecy: dict[int, AuraSecrecyFlag] | None = None,
        dispels: dict[int, DispelType] | None = None,
        flags: dict[int, AuraFlags] | None = None,
    ):
        self.kind = kind
        self.names: dict[str, list[Hit]] = {}
        self.ids: dict[int, Hit] = {}
        for name, ids in rows.values():
            key = normalize(name)
            if not key or len(name) > 160 or not name.isprintable() or not ids:
                raise ValueError(f"Invalid {kind} name or empty ID list")
            for number in ids:
                if number in self.ids or not 0 < number <= 2147483646:
                    raise ValueError(f"Invalid or duplicate {kind} ID {number}")
                hit = Hit(
                    kind,
                    name,
                    number,
                    number in debuffs,
                    durations.get(number) if durations else None,
                    secrecy.get(number) if secrecy else None,
                    dispels.get(number) if dispels else None,
                    flags.get(number) if flags else None,
                )
                self.ids[number] = hit
                self.names.setdefault(key, []).append(hit)
        for hits in self.names.values():
            hits.sort(key=lambda hit: hit.id)
        self.words = max((len(name.split()) for name in self.names), default=0)

    def fixed_seconds(self, ids: tuple[int, ...]) -> float | None:
        """An indefinite variant cannot supply a timer. Unknown or varying values are ambiguous."""
        fixed: set[float] = set()
        for number in ids:
            hit = self.ids.get(number)
            if not hit or hit.duration_seconds in (None, "variable"):
                return None
            if isinstance(hit.duration_seconds, float):
                fixed.add(hit.duration_seconds)
        return next(iter(fixed)) if len(fixed) == 1 else None

    def aura_flag(self, ids: tuple[int, ...]) -> AuraSecrecyFlag | Literal["mixed"] | None:
        """Only a unanimous NeverSecret flag supports an exemption for an ID list."""
        values: set[AuraSecrecyFlag | None] = {
            hit.aura_secrecy_flag if (hit := self.ids.get(i)) else None for i in ids
        }
        return "mixed" if len(values) > 1 else next(iter(values), None)

    def aura_info(self, ids: tuple[int, ...]) -> dict[str, object]:
        info = self.duration_info(ids)
        if flag := self.aura_flag(ids):
            info["aura_secrecy_flag"] = flag
        # A filter that excludes even one rank would narrow the player's request.
        if ids and all(i in self.ids for i in ids):
            first = self.ids[ids[0]]
            if first.dispel_type and all(self.ids[i].dispel_type == first.dispel_type for i in ids):
                info["dispel_type"] = first.dispel_type
            if first.aura_flags:
                shared = {
                    key: value
                    for key, value in first.aura_flags.items()
                    if all((self.ids[i].aura_flags or {}).get(key) == value for i in ids)
                }
                if shared:
                    info["aura_flags"] = shared
        return info

    def duration_info(self, ids: tuple[int, ...]) -> dict[str, object]:
        """Compact base durations for one exact selection or a rank family."""
        values = {i: hit.duration_seconds if (hit := self.ids.get(i)) else None for i in ids}
        distinct = set(values.values())
        if not distinct or distinct == {None}:
            return {}
        if len(distinct) == 1:
            value = next(iter(distinct))
            if isinstance(value, float):
                return {"base_duration_seconds": value}
            return {"duration_kind": value}
        if len(ids) > 8:
            return {"duration_kind": "mixed"}
        return {"base_duration_seconds_by_id": values}

    def exact(self, text: str, limit: int = 12) -> dict[str, int]:
        """Longest whole names in player text. Keep other same-name IDs searchable."""
        words = normalize(text).split()
        found: dict[str, int] = {}
        i = 0
        while i < len(words) and len(found) < limit:
            for end in range(min(len(words), i + self.words), i, -1):
                hits = self.names.get(" ".join(words[i:end]))
                if hits:
                    found[hits[0].name] = hits[0].id
                    i = end
                    break
            else:
                i += 1
        return found

    def search(self, query: str, limit: int, variants: bool = True) -> list[Hit]:
        key = normalize(query)
        if not key:
            return []
        if key.isdecimal():
            hit = self.ids.get(int(key)) if len(key) <= 10 else None
            return [hit] if hit else []
        if matches := self.names.get(key):
            return matches[:limit] if variants else matches[:1]
        parts = key.split()
        names = [name for name in self.names if all(part in name for part in parts)]
        names.sort(key=lambda name: (not name.startswith(key), len(name), name))
        suggestions = _item_suggestions(self.names, parts) if self.kind == "item" else []
        # A near-complete name can be a better match than an unrelated record
        # that contains the whole query. Only return candidates, never rewrite input.
        close = get_close_matches(key, self.names, n=min(4, limit), cutoff=0.88)
        names = list(dict.fromkeys([*close, *suggestions, *names]))
        per_name = limit if variants else 1
        return [hit for name in names[:limit] for hit in self.names[name][:per_name]][:limit]


@dataclass(frozen=True)
class GameData:
    build: str
    release: str
    items: Index
    spells: Index

    def search(
        self, kind: SearchKind, queries: list[str], limit: int = 12, *, item_variants: bool = True
    ) -> tuple[Hit, ...]:
        """Interleave terms and namespaces so one common term cannot consume a whole batch."""
        return self.batch([(kind, query) for query in queries], limit, item_variants=item_variants)

    def batch(
        self, terms: list[tuple[SearchKind, str]], limit: int = 12, *, item_variants: bool
    ) -> tuple[Hit, ...]:
        tables = {"item": self.items, "spell": self.spells}
        batches = [
            index.search(query, limit, variants=item_variants or key == "spell")
            for kind, query in dict.fromkeys(terms)
            for key, index in tables.items()
            if kind in ("both", key)
        ]
        result: dict[Hit, None] = {}
        for row in zip_longest(*batches):
            for hit in row:
                if hit:
                    result[hit] = None
                    if len(result) == limit:
                        return tuple(result)
        return tuple(result)


def read(path: Path) -> GameData:
    with gzip.open(path, "rb") as stream:
        raw = stream.read(32 * 1024 * 1024 + 1)
    if len(raw) > 32 * 1024 * 1024:
        raise ValueError("Game data exceeds 32 MiB")
    model = Export.model_validate_json(raw)
    if not model.items or not model.spells or not model.build.strip() or len(model.build) > 96:
        raise ValueError("Expected a client build and nonempty item and spell tables")
    canonical = json.dumps(model.model_dump(exclude_unset=True), sort_keys=True).encode()
    release = "game-v1-" + hashlib.sha256(canonical).hexdigest()[:16]
    return GameData(
        model.build,
        release,
        Index("item", model.items),
        Index(
            "spell",
            model.spells,
            frozenset(model.debuff_ids),
            model.spell_durations_ms,
            model.spell_aura_secrecy,
            model.spell_dispel_types,
            model.spell_aura_flags,
        ),
    )


@cache
def _load(path: Path) -> GameData:
    if not path.exists():
        return GameData("", "unavailable", Index("item", {}), Index("spell", {}))
    return read(path)


def current() -> GameData:
    """One consistent snapshot until restart, including across assisted turns."""
    return _load(Path(os.environ.get("AURAGOBLIN_GAME_DATA", DEFAULT)))
