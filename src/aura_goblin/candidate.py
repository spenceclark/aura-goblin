"""Experimental player buff icons with a five-second expiry glow."""

import secrets

from .codec import ALPHABET, encode
from .document import inspect
from .serialization import MutableTable, Table

# SecretAuraRanks.lua, Druid / Rejuvenation. Same-name client matches include
# extra spells outside the player rank family.
_REJUVENATION_RANKS = (774, 1058, 1430, 2090, 2091, 3627, 8910, 9839, 9840, 9841, 25299)


def rejuvenation() -> str:
    return _expiry_icon("Rejuvenation", "DRUID", _REJUVENATION_RANKS, own_only=True)


def slice_and_dice() -> str:
    return _expiry_icon("Slice and Dice", "ROGUE", (5171, 6774))


def _expiry_icon(
    name: str, player_class: str, ranks: tuple[int, ...], *, own_only: bool = False
) -> str:
    uid = "".join(secrets.choice(ALPHABET) for _ in range(11))
    trigger: MutableTable = {
        "type": "secretAura",
        "unit": "player",
        "debuffType": "HELPFUL",
        "secretShowOn": "showOnActive",
        "secretUseSpellIDs": True,
        "useExactSpellId": True,
        "auraspellids": {i: str(spell_id) for i, spell_id in enumerate(ranks, 1)},
    }
    if own_only:
        trigger["nativeFilters"] = {"PLAYER": True}
    regions: Table = {
        1: {"type": "subbackground"},
        2: {"type": "subglow", "glow": False, "glowType": "buttonOverlay"},
    }
    glow = next(i for i, part in regions.items() if part["type"] == "subglow")
    icon: Table = {
        "id": f"{name} • AuraGoblin",
        "uid": uid,
        "internalVersion": 94,
        "tocversion": 16001,
        "regionType": "icon",
        "icon": True,
        "iconSource": -1,
        "cooldown": True,
        "width": 48,
        "height": 48,
        "anchorFrameType": "SCREEN",
        "anchorPoint": "CENTER",
        "selfPoint": "CENTER",
        "xOffset": 0,
        "yOffset": -80,
        "load": {"use_class": True, "class": {"single": player_class, "multi": {}}},
        "triggers": {1: {"trigger": trigger, "untrigger": {}}, "activeTriggerMode": 1},
        "subRegions": regions,
        "conditions": {
            1: {
                "check": {"trigger": 1, "variable": "faAuraRemaining", "op": "<", "value": 5},
                "changes": {1: {"property": f"sub.{glow}.glow", "value": True}},
            },
        },
        "actions": {"init": {}, "start": {}, "finish": {}},
        "animation": {
            "start": {"type": "none"},
            "main": {"type": "none"},
            "finish": {"type": "none"},
        },
        "information": {},
        # Otherwise MigrateAppearance rebuilds legacy elements and drops the glow.
        "blizzardAuraDisplay": {"sharedDisplay": True, "maxIcons": 1},
    }
    result = encode({"m": "d", "v": 1421, "s": "1.4.73", "d": icon})
    inspect(result)
    return result
