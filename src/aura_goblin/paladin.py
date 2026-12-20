"""Paladin rank filters and the two-row Seal and Judgement tracker."""

from . import layouts
from .codec import encode
from .compatibility import PACK
from .document import inspect
from .serialization import AuraError, Table


def _row(
    *, player: bool, standalone: bool = False, own: bool = False, effect: str | None = None
) -> Table:
    # Seal seeds expand via SecretAuraRanks. Judgements are named target effects.
    template = PACK.templates["seal" if player else "judgement"]
    if effect is not None and (player or effect not in PACK.judgements):
        raise AuraError("Choose a supported Judgement effect.")
    names = tuple(map(str, PACK.seal_seeds.values())) if player else tuple(PACK.judgements)
    trigger: Table = {
        "type": "secretAura",
        "unit": template.unit,
        "debuffType": template.filter,
        "secretShowOn": "showOnActive",
        "secretUseRankSpellIDs": True,
        "auraRankSpellIDs": {1: effect} if effect else dict(enumerate(names, 1)),
        "secretUseSpellIDs": False,
        "auraspellids": {},
    }
    if own:
        trigger = {**trigger, "nativeFilters": {"PLAYER": True}}
    accent: Table = {1: 1, 2: 0.82, 3: 0.35, 4: 1} if player else {1: 0.48, 2: 0.83, 3: 1, 4: 1}
    if standalone:
        name, y = ("Seal" if player else effect or template.name), -120
    else:
        name, y = ("Active Seal", 0) if player else ("Target Judgements", -58)
    return {
        **layouts.icon(name, template.player_class, y),
        "cooldownSwipe": True,
        "cooldownTextDisabled": True,
        "triggers": {1: {"trigger": trigger, "untrigger": {}}, "activeTriggerMode": 1},
        "blizzardAuraDisplay": {
            "sharedDisplay": True,
            "maxIcons": 1 if player or standalone else len(names),
            "growth": "DOWN",
            "spacing": 6,
        },
        "subRegions": {
            1: {"type": "subbackground"},
            2: layouts.countdown_text(),
            3: layouts.subtext("YOU" if player else "TARGET", 11, 10, accent),
            4: layouts.subtext("%n", 15, -8, {1: 1, 2: 1, 3: 1, 4: 1}),
        },
    }


def seal_icon() -> str:
    return layouts.export_icon(_row(player=True, standalone=True))


def judgement_icon(effect: str | None = None, *, own: bool = True) -> str:
    return layouts.export_icon(_row(player=False, standalone=True, own=own, effect=effect))


def seal_tracker() -> str:
    taken: set[str] = set()
    group = layouts.group(
        "Paladin Seals", -105, -120, player_class=PACK.templates["seal"].player_class, taken=taken
    )
    children: Table = {
        i: {**_row(player=player), "uid": layouts.fresh_uid(taken)}
        for i, player in enumerate((True, False), 1)
    }
    paste = encode({"m": "d", "v": 1421, "s": PACK.addon, "d": group, "c": children})
    inspect(paste)
    return paste
