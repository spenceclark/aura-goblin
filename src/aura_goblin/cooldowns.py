"""Spell cooldown icons: the legacy Cooldown Progress (Spell) trigger with a tested layout.

The trigger fields follow a cooldown icon a player exported from ForeverAuras 1.4.74
and used in game. The spell is stored as one ID without exact matching, so the
addon resolves it by name to the rank the player knows and follows overrides.
"""

import secrets
from collections.abc import Mapping
from typing import Literal

from .codec import ALPHABET, encode
from .compatibility import PACK
from .document import inspect
from .serialization import AuraError, MutableTable, Table
from .spells import CLASSES, check_ids, containing

type Show = Literal["cooldown", "ready", "always"]
SHOW: dict[Show, str] = {
    "cooldown": "showOnCooldown",
    "ready": "showOnReady",
    "always": "showAlways",
}
SHOW_LABEL: dict[Show, str] = {
    "cooldown": "While on cooldown",
    "ready": "When ready",
    "always": "Always shown",
}
EVENT = "Cooldown Progress (Spell)"


def cooldown_icon(
    name: str, player_class: str | None, ids: tuple[int, ...], show: Show = "always"
) -> str:
    """A 48 px icon with the game's cooldown swipe and numbers for one spell."""
    spell_id = min(check_ids(ids))
    trigger: MutableTable = {
        "type": "spell",
        "event": EVENT,
        "unit": "player",
        "debuffType": "HELPFUL",
        "use_alwaystrue": True,
        "use_spellName": True,
        "spellName": spell_id,
        "use_genericShowOn": True,
        "genericShowOn": SHOW[show],
        "use_track": True,
    }
    icon: Table = {
        "id": f"{name} cooldown • AuraGoblin",
        "uid": "".join(secrets.choice(ALPHABET) for _ in range(11)),
        "internalVersion": PACK.schema_version,
        "tocversion": PACK.interface,
        "regionType": "icon",
        "icon": True,
        "iconSource": -1,
        "cooldown": True,
        "inverse": True,
        "width": 48,
        "height": 48,
        "anchorFrameType": "SCREEN",
        "anchorPoint": "CENTER",
        "selfPoint": "CENTER",
        "xOffset": 0,
        "yOffset": -80,
        "load": {"use_class": True, "class": {"single": player_class, "multi": {}}}
        if player_class
        else {},
        "triggers": {1: {"trigger": trigger, "untrigger": {}}, "activeTriggerMode": -10},
        "subRegions": {1: {"type": "subbackground"}},
        "conditions": {},
        "actions": {"init": {}, "start": {}, "finish": {}},
        "animation": {
            "start": {"type": "none"},
            "main": {"type": "none"},
            "finish": {"type": "none"},
        },
        "information": {},
    }
    result = encode({"m": "d", "v": 1421, "s": PACK.addon, "d": icon})
    inspect(result)
    return result


def _trigger(icon: Table) -> Table:
    triggers = icon.get("triggers")
    entry = triggers.get(1) if isinstance(triggers, Mapping) else None
    trigger = entry.get("trigger") if isinstance(entry, Mapping) else None
    return trigger if isinstance(trigger, Mapping) else {}


def is_cooldown(icon: Table) -> bool:
    trigger = _trigger(icon)
    return trigger.get("type") == "spell" and trigger.get("event") == EVENT


def spell_id(icon: Table) -> int:
    value = _trigger(icon).get("spellName")
    if isinstance(value, bool) or not isinstance(value, int):
        raise AuraError("Unsupported cooldown spell.")
    return check_ids((value,))[0]


def show(icon: Table) -> Show:
    saved = _trigger(icon).get("genericShowOn")
    for mode, value in SHOW.items():
        if saved == value:
            return mode
    raise AuraError("Unsupported cooldown visibility.")


def label(icon: Table) -> str:
    number = spell_id(icon)
    known = containing(number)
    return known.label if known else f"Spell {number}"


def template(icon: Table) -> Table | None:
    """The tested layout rebuilt from the icon's own spell, class and visibility."""
    try:
        number = spell_id(icon)
        mode = show(icon)
    except AuraError:
        return None
    load = icon.get("load")
    if not isinstance(load, Mapping):
        return None
    player_class: str | None = None
    if load.get("use_class") is True:
        single = load.get("class")
        single = single.get("single") if isinstance(single, Mapping) else None
        if single not in CLASSES:
            return None
        player_class = str(single)
    elif load and set(load) != {"use_never"}:
        return None
    return inspect(cooldown_icon("spell", player_class, (number,), mode)).original["d"]  # type: ignore[return-value]
