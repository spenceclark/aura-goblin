"""Modern aura layouts shared by all spells."""

from . import layouts
from .duration import TotalDuration
from .serialization import MutableTable, Table
from .validation import AuraType


def named_icon(
    name: str,
    player_class: str | None,
    filters: tuple[str, ...],
    *,
    target: bool,
    own_only: bool,
    aura_type: AuraType | None,
) -> str:
    """FA Name(s) accepts both rank seed IDs and reviewed effect names."""
    aura_type = aura_type or ("debuff" if target else "buff")
    trigger: MutableTable = {
        "type": "secretAura",
        "unit": "target" if target else "player",
        "debuffType": "HARMFUL" if aura_type == "debuff" else "HELPFUL",
        "secretShowOn": "showOnActive",
        "secretUseRankSpellIDs": True,
        "auraRankSpellIDs": dict(enumerate(filters, 1)),
        "secretUseSpellIDs": False,
        "auraspellids": {},
    }
    if own_only:
        trigger["nativeFilters"] = {"PLAYER": True}
    return layouts.export_icon(aura_frame(name, player_class, trigger, labelled=True))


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
    return layouts.export_icon(aura_frame(name, player_class, trigger, labelled=False))


def aura_frame(name: str, player_class: str | None, trigger: Table, *, labelled: bool) -> Table:
    """The same two approved presentations can host any validated aura trigger."""
    base: Table = {
        **layouts.icon(name, player_class, -120 if labelled else -80),
        "triggers": {1: {"trigger": trigger, "untrigger": {}}, "activeTriggerMode": 1},
    }
    if labelled:
        target = trigger["unit"] == "target"
        accent: Table = {1: 0.48, 2: 0.83, 3: 1, 4: 1} if target else {1: 1, 2: 0.82, 3: 0.35, 4: 1}
        return {
            **base,
            "cooldownSwipe": True,
            "cooldownTextDisabled": True,
            "blizzardAuraDisplay": {
                "sharedDisplay": True,
                "maxIcons": 1,
                "growth": "DOWN",
                "spacing": 6,
            },
            "subRegions": {
                1: {"type": "subbackground"},
                2: layouts.countdown_text(aura_format="compact"),
                3: layouts.subtext("TARGET" if target else "YOU", 11, 10, accent),
                4: layouts.subtext("%n", 15, -8, {1: 1, 2: 1, 3: 1, 4: 1}),
            },
        }
    regions: Table = {
        1: {"type": "subbackground"},
        2: {"type": "subglow", "glow": False, "glowType": "buttonOverlay"},
    }
    glow = next(i for i, part in regions.items() if part["type"] == "subglow")
    return {
        **base,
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
