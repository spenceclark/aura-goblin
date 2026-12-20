"""Load the bundled, content-pinned compatibility release. No runtime downloads."""

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .validation import Digest

type Recipe = Literal["druid", "seal", "moonfire", "judgement", "spell", "cooldown"]


class Record(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)


class Source(Record):
    path: str
    sha256: Digest


class Rule(Record):
    source: str
    guidance: str


class Template(Record):
    name: str
    player_class: Literal["DRUID", "PALADIN"]
    unit: Literal["player", "target"]
    filter: Literal["HELPFUL", "HARMFUL"]
    fixture: str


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
    templates: dict[Recipe, Template]
    ranks: dict[str, tuple[int, ...]]
    seal_seeds: dict[str, int]
    judgements: dict[str, tuple[int, ...]]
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
