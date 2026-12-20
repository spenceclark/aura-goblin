"""Modern aura layouts and the Druid example recipes."""

from . import layouts
from .compatibility import PACK
from .duration import TotalDuration
from .serialization import MutableTable, Table
from .validation import AuraType


def rejuvenation() -> str:
    return expiry_icon("Rejuvenation", "DRUID", PACK.ranks["Rejuvenation"], own_only=True)


def moonfire() -> str:
    return expiry_icon("Moonfire", "DRUID", PACK.ranks["Moonfire"], own_only=True, target=True)


def expiry_icon(
    name: str,
    player_class: str | None,
    ranks: tuple[int, ...],
    *,
    own_only: bool = False,
    target: bool = False,
    aura_type: AuraType | None = None,
    match_by_duration: TotalDuration | None = None,
) -> str:
    # Legacy callers did not specify polarity.
    aura_type = aura_type or ("debuff" if target else "buff")
    trigger: MutableTable = {
        "type": "secretAura",
        "unit": "target" if target else "player",
        "debuffType": "HARMFUL" if aura_type == "debuff" else "HELPFUL",
        "secretShowOn": "showOnActive",
        "secretUseSpellIDs": True,
        "useExactSpellId": True,
        "auraspellids": {i: str(spell_id) for i, spell_id in enumerate(ranks, 1)},
    }
    if match_by_duration:
        if ranks:
            raise ValueError("Choose spell matching or total duration.")
        trigger.update(match_by_duration.fields())
    if own_only:
        trigger["nativeFilters"] = {"PLAYER": True}
    regions: Table = {
        1: {"type": "subbackground"},
        2: {"type": "subglow", "glow": False, "glowType": "buttonOverlay"},
    }
    glow = next(i for i, part in regions.items() if part["type"] == "subglow")
    icon: Table = {
        **layouts.icon(name, player_class),
        "triggers": {1: {"trigger": trigger, "untrigger": {}}, "activeTriggerMode": 1},
        "subRegions": regions,
        "conditions": {
            1: {
                "check": {"trigger": 1, "variable": "faAuraRemaining", "op": "<", "value": 5},
                "changes": {1: {"property": f"sub.{glow}.glow", "value": True}},
            },
        },
        # Otherwise MigrateAppearance rebuilds legacy elements and drops the glow.
        "blizzardAuraDisplay": {"sharedDisplay": True, "maxIcons": 1},
    }
    return layouts.export_icon(icon)
