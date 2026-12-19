"""Paladin seal and target Judgement tracker for ForeverAuras 1.4.73."""

import secrets

from .codec import ALPHABET, encode
from .document import inspect
from .serialization import MutableTable, Table

# One rank per family in SecretAuraRanks.lua. The Modern Name(s) filter
# expands ranks and same-name aura IDs. Judgements are separate target effects.
_FAMILIES = {
    "Command": 20375,
    "Fury": 20163,
    "Justice": 20164,
    "Light": 20165,
    "Righteousness": 20154,
    "Wisdom": 20166,
    "the Crusader": 21082,
}


def _display(name: str, region: str, x: int, y: int) -> MutableTable:
    return {
        "id": name,
        "uid": "".join(secrets.choice(ALPHABET) for _ in range(11)),
        "internalVersion": 94,
        "tocversion": 16001,
        "regionType": region,
        "anchorFrameType": "SCREEN",
        "anchorPoint": "CENTER",
        "selfPoint": "CENTER",
        "xOffset": x,
        "yOffset": y,
        "load": {"use_class": True, "class": {"single": "PALADIN", "multi": {}}},
        "triggers": {},
        "conditions": {},
        "actions": {"init": {}, "start": {}, "finish": {}},
        "animation": {phase: {"type": "none"} for phase in ("start", "main", "finish")},
        "information": {},
    }


def _text(value: str, size: int, y: int, color: Table) -> MutableTable:
    timer = value == "%p"
    return {
        "type": "subtext",
        "text_visible": True,
        "text_text": value,
        "text_font": "Friz Quadrata TT",
        "text_fontSize": size,
        "text_fontType": "OUTLINE",
        "text_automaticWidth": "Auto",
        "text_color": color,
        "text_justify": "CENTER" if timer else "LEFT",
        "text_selfPoint": "CENTER" if timer else "LEFT",
        "anchor_point": "CENTER" if timer else "RIGHT",
        "text_anchorXOffset": 0 if timer else 10,
        "text_anchorYOffset": y,
    }


def _row(*, player: bool) -> Table:
    names: Table = {
        i: str(spell_id) if player else f"Judgement of {family}"
        for i, (family, spell_id) in enumerate(_FAMILIES.items(), 1)
    }
    trigger: Table = {
        "type": "secretAura",
        "unit": "player" if player else "target",
        "debuffType": "HELPFUL" if player else "HARMFUL",
        "secretShowOn": "showOnActive",
        "secretUseRankSpellIDs": True,
        "auraRankSpellIDs": names,
        "secretUseSpellIDs": False,
        "auraspellids": {},
    }
    timer = _text("%p", 16, 0, {1: 1, 2: 1, 3: 1, 4: 1})
    timer.update(
        {
            "text_text_format_p_format": "timed",
            "text_text_format_p_time_format": -2,
            "text_text_format_p_time_dynamic_threshold": 3,
            "text_text_format_p_time_precision": 1,
        }
    )
    accent: Table = {1: 1, 2: 0.82, 3: 0.35, 4: 1} if player else {1: 0.48, 2: 0.83, 3: 1, 4: 1}
    row = _display(
        "AuraGoblin - Active Seal" if player else "AuraGoblin - Target Judgements",
        "icon",
        0,
        0 if player else -58,
    )
    row.update(
        {
            "width": 48,
            "height": 48,
            "icon": True,
            "iconSource": -1,
            "cooldown": True,
            "cooldownSwipe": True,
            "cooldownTextDisabled": True,
            "triggers": {1: {"trigger": trigger, "untrigger": {}}, "activeTriggerMode": 1},
            "blizzardAuraDisplay": {
                "sharedDisplay": True,
                "maxIcons": 1 if player else len(_FAMILIES),
                "growth": "DOWN",
                "spacing": 6,
            },
            "subRegions": {
                1: {"type": "subbackground"},
                2: timer,
                3: _text("YOU" if player else "TARGET", 11, 10, accent),
                4: _text("%n", 15, -8, {1: 1, 2: 1, 3: 1, 4: 1}),
            },
        }
    )
    return row


def seal_tracker() -> str:
    group = _display("AuraGoblin - Paladin Seals", "group", -105, -120)
    children: Table = {1: _row(player=True), 2: _row(player=False)}
    paste = encode({"m": "d", "v": 1421, "s": "1.4.73", "d": group, "c": children})
    inspect(paste)
    return paste
