"""Player Class on Forever uses the single starter spec, independent of talent trees."""

from collections.abc import Mapping
from typing import Literal

from .serialization import AuraError, MutableTable, Table, Value

type ClassToken = Literal[
    "DRUID", "HUNTER", "MAGE", "PALADIN", "PRIEST", "ROGUE", "SHAMAN", "WARLOCK", "WARRIOR"
]

# wowf 1.60.1.71542, ChrClasses.Filename joined to ChrSpecialization.ID
# on ChrClasses.ID = ChrSpecialization.ClassID (one row per playable class).
STARTER_SPEC: dict[str, int] = {
    "DRUID": 1484,
    "HUNTER": 1485,
    "MAGE": 1482,
    "PALADIN": 1486,
    "PRIEST": 1487,
    "ROGUE": 1488,
    "SHAMAN": 1489,
    "WARLOCK": 1490,
    "WARRIOR": 1491,
}
_CLASS = {number: token for token, number in STARTER_SPEC.items()}


def native(token: str | None) -> MutableTable:
    if token is None:
        return {}
    if token not in STARTER_SPEC:
        raise AuraError("Choose a Forever player class.")
    return {
        "use_class_and_spec": True,
        "class_and_spec": {"single": STARTER_SPEC[token], "multi": {}},
    }


def read(load: Table) -> str | None:
    """Read only the enabled single-choice field. Legacy use_class is inactive."""
    if "use_class_and_spec" not in load:
        return None
    choice = load.get("class_and_spec")
    number = choice.get("single") if isinstance(choice, Mapping) else None
    if load["use_class_and_spec"] is not True or type(number) is not int or number not in _CLASS:
        raise AuraError("AuraGoblin supports one known player class per display.")
    return _CLASS[number]


def expected(load: Table) -> MutableTable:
    """Reconstruct the approved shape for strict comparison, including older exports."""
    token = read(load)
    if token:
        # FA modernization may mirror the single choice into the multi table.
        number = STARTER_SPEC[token]
        choice = load["class_and_spec"]
        if isinstance(choice, Mapping):
            if "multi" not in choice:
                return {"use_class_and_spec": True, "class_and_spec": {"single": number}}
            if choice["multi"] == {number: True}:
                return {
                    "use_class_and_spec": True,
                    "class_and_spec": {"single": number, "multi": {number: True}},
                }
        return native(token)
    if load.get("use_class") is True:
        choice = load.get("class")
        legacy = choice.get("single") if isinstance(choice, Mapping) else None
        if isinstance(legacy, str) and legacy in STARTER_SPEC:
            return {"use_class": True, "class": {"single": legacy, "multi": {}}}
    return {}


def inactive(value: Value | None) -> bool:
    return (
        isinstance(value, Mapping)
        and value.get("use_class") is True
        and "use_class_and_spec" not in value
    )


def describe(load: Table) -> str:
    if token := read(load):
        return f" Loads only for {token.title()} characters."
    if inactive(load):
        return " The legacy class field is inactive. Set Player Class to restrict loading."
    return ""
