"""Load the bundled, content-pinned compatibility release. No runtime downloads."""

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .class_load import ClassToken
from .validation import Digest, DisplayName, SpellKey

type Recipe = str  # Starter identifiers are looked up in the pinned pack.
type DisplayKind = Literal["spell", "rank", "effect", "cooldown", "resource"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Source(Record):
    path: str
    sha256: Digest


class Rule(Record):
    source: str
    guidance: str


class AuraScope(Record):
    unit: Literal["player", "target"]
    filter: Literal["HELPFUL", "HARMFUL"]


class EffectGroup(AuraScope):
    names: dict[DisplayName, tuple[int, ...]] = Field(min_length=1, max_length=64)


class Template(AuraScope):
    name: DisplayName
    player_class: ClassToken | None
    spell: SpellKey | None
    families: tuple[SpellKey, ...] = Field(max_length=64)
    own_only: bool
    fixture: str


class Member(Record):
    preset: Recipe
    name: DisplayName
    y: int
    own_only: bool
    max_icons: int = Field(ge=1, le=64)


class Group(Record):
    name: DisplayName
    x: int
    y: int
    members: tuple[Member, ...] = Field(min_length=1)


class Pack(Record):
    id: str
    release: str
    addon: str
    accepted: tuple[str, ...]
    interface: int
    schema_version: int = Field(alias="schema")
    commit: str
    spell_build: int
    transmissions: tuple[int, ...]
    sources: dict[str, Source]
    rules: dict[str, Rule]
    default_preset: Recipe
    templates: dict[Recipe, Template]
    groups: dict[str, Group]
    rank_seeds: dict[SpellKey, int]
    effects: dict[SpellKey, EffectGroup]
    icon_defaults: dict[str, bool]
    evidence: tuple[str, ...]

    def guide(self, rule_id: str) -> str:
        return self.rules[rule_id].guidance


def load_pack() -> Pack:
    source = Path(__file__).with_name("packs") / "fa-1.4.73-m1.json"
    pack = Pack.model_validate_json(source.read_bytes())
    raw = pack.model_dump(by_alias=True, exclude={"id"})
    digest = hashlib.sha256(json.dumps(raw, sort_keys=True).encode()).hexdigest()[:12]
    if pack.id != f"{pack.release}-{digest}" or any(
        r.source not in pack.sources for r in pack.rules.values()
    ):
        raise RuntimeError("Compatibility pack verification failed.")
    return pack


PACK = load_pack()
