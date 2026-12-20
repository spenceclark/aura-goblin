"""ForeverAuras Modern candidate and native filters for player and target auras."""

from collections.abc import Mapping
from types import MappingProxyType
from typing import Annotated, Literal, Self, cast, get_args

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    PlainSerializer,
    ValidationError,
    WithJsonSchema,
    model_validator,
)

from .serialization import MutableTable, Table
from .validation import AuraType, DesignError

Dispel = Literal["Magic", "Curse", "Disease", "Poison", "Bleed", "Enrage"]
DISPELS: tuple[str, ...] = get_args(Dispel)

# BlizzardAuraDisplay.lua FilterString, RawCandidateFilters and FilterApplies.
# PLAYER belongs to the separate caster setting. Nameplate flags do not apply.
NATIVE = {
    "RAID": "you can apply the buff or dispel the debuff",
    "RAID_IN_COMBAT": "shown on raid frames in combat",
    "RAID_PLAYER_DISPELLABLE": "someone in your raid can dispel it",
    "DISPELLABLE": "can be dispelled, purged or stolen regardless of your group's abilities",
    "CANCELABLE": "you can cancel it",
    "EXTERNAL_DEFENSIVE": "external defensive",
    "BIG_DEFENSIVE": "big defensive",
    "IMPORTANT": "important buff",
    "CROWD_CONTROL": "crowd control",
}
BOOLEAN = {
    "isFromPlayerOrPlayerPet": "cast by any player or player pet",
    "canApplyAura": "your character can apply it",
    "isStealable": "stealable",
    "isBossAura": "boss aura",
    "isRoleAura": "relevant to your role",
    "isBossOrRoleAura": "boss or role aura",
    "isPriorityAura": "priority debuff",
}
FLAGS = NATIVE | BOOLEAN
BUFF_ONLY = {"CANCELABLE", "EXTERNAL_DEFENSIVE", "BIG_DEFENSIVE", "IMPORTANT", "isStealable"}
DEBUFF_ONLY = {"CROWD_CONTROL", "isBossAura", "isRoleAura", "isBossOrRoleAura", "isPriorityAura"}


def _flags(values: Mapping[str, bool]) -> Mapping[str, bool]:
    if values.keys() - FLAGS.keys():
        raise ValueError("Choose supported player or target aura flags.")
    return MappingProxyType(dict(values))


def flag_schema() -> dict[str, object]:
    properties = {}
    for key, label in FLAGS.items():
        scope = "Buff only. " if key in BUFF_ONLY else "Debuff only. " if key in DEBUFF_ONLY else ""
        properties[key] = {"type": "boolean", "description": scope + label}
    return {
        "type": "object",
        "additionalProperties": False,
        "properties": properties,
        "description": "True requires, false excludes, omit for either. Use only requested or verified properties.",
    }


type DispelTypes = Annotated[
    tuple[Dispel, ...],
    BeforeValidator(
        lambda value: tuple(cast(list[object], value)) if isinstance(value, list) else value
    ),
    AfterValidator(lambda values: tuple(sorted(values, key=DISPELS.index))),
]


class AuraFilters(BaseModel):
    """Narrow an aura by properties alongside spell or duration. Match any included type and all flags."""

    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)
    include_dispel_types: DispelTypes = ()
    exclude_dispel_types: DispelTypes = ()
    aura_flags: Annotated[
        Mapping[str, bool],
        AfterValidator(_flags),
        PlainSerializer(dict),
        WithJsonSchema(flag_schema()),
    ] = Field(default_factory=lambda: MappingProxyType({}))

    def __deepcopy__(self, memo: dict[int, object] | None = None) -> Self:
        # Everything is immutable, including the flags in pending choice previews.
        return self

    def __hash__(self) -> int:
        return hash(
            (
                self.include_dispel_types,
                self.exclude_dispel_types,
                frozenset(self.aura_flags.items()),
            )
        )

    @model_validator(mode="after")
    def _consistent(self) -> Self:
        names = self.include_dispel_types + self.exclude_dispel_types
        if not names and not self.aura_flags:
            raise ValueError("Choose a dispel type or aura flag.")
        if len(set(names)) != len(names):
            raise ValueError("Choose each dispel type only once.")
        flags = self.aura_flags
        either = flags.get("isBossOrRoleAura")
        pair = (flags.get("isBossAura"), flags.get("isRoleAura"))
        if (either is False and True in pair) or (either is True and pair == (False, False)):
            raise ValueError("Boss and role flags conflict.")
        return self

    def check(self, kind: AuraType) -> None:
        if self.aura_flags.keys() & (BUFF_ONLY if kind == "debuff" else DEBUFF_ONLY):
            raise DesignError("Choose aura flags that apply to this buff or debuff.")

    def describe(self) -> str:
        parts: list[str] = []
        if self.include_dispel_types:
            parts.append("include " + " or ".join(self.include_dispel_types))
        if self.exclude_dispel_types:
            parts.append("exclude " + " and ".join(self.exclude_dispel_types))
        for key, value in self.aura_flags.items():
            parts.append(("require " if value else "exclude ") + FLAGS[key])
        return ", ".join(parts)


def native(trigger: Table) -> MutableTable:
    raw = trigger.get("nativeFilters", {})
    if not isinstance(raw, Mapping):
        raise DesignError("Invalid native aura filters.")
    return dict(raw)


def set_caster(trigger: MutableTable, mine: bool) -> None:
    values = native(trigger)
    if mine:
        values["PLAYER"] = True
    else:
        values.pop("PLAYER", None)
    if values:
        trigger["nativeFilters"] = values
    else:
        trigger.pop("nativeFilters", None)


def write(trigger: MutableTable, filters: AuraFilters | None) -> None:
    """Replace only the supported property filters, preserving the caster."""
    mine = native(trigger).get("PLAYER") is True
    for field in (*BOOLEAN, "nativeFilters", "includeDispelTypes", "excludeDispelTypes"):
        trigger.pop(field, None)
    if filters:
        filters.check("debuff" if trigger.get("debuffType") == "HARMFUL" else "buff")
        for key, types in (
            ("includeDispelTypes", filters.include_dispel_types),
            ("excludeDispelTypes", filters.exclude_dispel_types),
        ):
            if types:
                trigger[key] = {"" if name == "Enrage" else name: True for name in types}
        trigger.update({k: v for k, v in filters.aura_flags.items() if k in BOOLEAN})
        trigger["nativeFilters"] = {k: v for k, v in filters.aura_flags.items() if k in NATIVE}
    set_caster(trigger, mine)


def _types(trigger: Table, field: str) -> list[str]:
    raw = trigger.get(field, {})
    if not isinstance(raw, Mapping) or any(
        (k != "" and (k == "Enrage" or k not in DISPELS)) or v is not True for k, v in raw.items()
    ):
        raise DesignError("Invalid native dispel filter.")
    return [str(k) if k else "Enrage" for k in raw]


def read(trigger: Table) -> AuraFilters | None:
    flags = native(trigger)
    if flags.pop("PLAYER", True) is not True or any(k not in NATIVE for k in flags):
        raise DesignError("Unsupported native aura filter.")
    flags.update({k: trigger[k] for k in BOOLEAN if k in trigger})
    include = _types(trigger, "includeDispelTypes")
    exclude = _types(trigger, "excludeDispelTypes")
    if not (flags or include or exclude):
        return None
    try:
        filters = AuraFilters.model_validate(
            dict(include_dispel_types=include, exclude_dispel_types=exclude, aura_flags=flags)
        )
    except ValidationError as exc:
        raise DesignError("Invalid or conflicting native aura filters.") from exc
    filters.check("debuff" if trigger.get("debuffType") == "HARMFUL" else "buff")
    return filters
