"""Shared layout defaults for new ForeverAuras displays."""

import secrets
from typing import Literal

from . import class_load
from .codec import ALPHABET, encode
from .compatibility import PACK
from .document import inspect
from .serialization import MutableTable, Table, Value


def fresh_uid(taken: set[str] | None = None) -> str:
    """Reserve each generated UID when making a copy or converting a tree."""
    while True:
        uid = "".join(secrets.choice(ALPHABET) for _ in range(11))
        if taken is None:
            return uid
        if uid not in taken:
            taken.add(uid)
            return uid


def _display(name: str, region: str, player_class: str | None, x: Value, y: Value) -> MutableTable:
    return {
        "id": name,
        "internalVersion": PACK.schema_version,
        "tocversion": PACK.interface,
        "regionType": region,
        "anchorFrameType": "SCREEN",
        "anchorPoint": "CENTER",
        "selfPoint": "CENTER",
        "xOffset": x,
        "yOffset": y,
        "load": class_load.native(player_class),
        "conditions": {},
        "actions": {"init": {}, "start": {}, "finish": {}},
        "animation": {phase: {"type": "none"} for phase in ("start", "main", "finish")},
        "information": {},
    }


def group(
    name: str, x: Value, y: Value, *, player_class: str | None = None, taken: set[str] | None = None
) -> MutableTable:
    return {**_display(name, "group", player_class, x, y), "uid": fresh_uid(taken), "triggers": {}}


def icon(name: str, player_class: str | None, y: int = -80) -> MutableTable:
    """A template without a UID so it can also be used to validate imported icons."""
    return {
        **_display(name, "icon", player_class, 0, y),
        "icon": True,
        "iconSource": -1,
        "cooldown": True,
        "width": 48,
        "height": 48,
    }


def export_icon(layout: Table) -> str:
    row: MutableTable = {**layout, "uid": fresh_uid()}
    paste = encode({"m": "d", "v": 1421, "s": PACK.addon, "d": row})
    inspect(paste)
    return paste


def subtext(value: str, size: int, y: int, color: Table) -> MutableTable:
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


type AuraTimeFormat = Literal["compact", "seconds"]

# SecretAuraAppearance passes these style IDs to DurationText.lua. Ordinary
# cooldown subtexts use a different formatter and keep their existing template.
TIME_FORMAT = "text_text_format_p_time_format"
AURA_TIME_FORMATS: dict[AuraTimeFormat, int] = {"compact": -3, "seconds": -2}


def countdown_text(*, aura_format: AuraTimeFormat | None = None) -> MutableTable:
    timer = subtext("%p", 16, 0, {1: 1, 2: 1, 3: 1, 4: 1})
    timer.update(
        {
            "text_text_format_p_format": "timed",
            TIME_FORMAT: AURA_TIME_FORMATS[aura_format] if aura_format else -2,
            "text_text_format_p_time_dynamic_threshold": 3,
            "text_text_format_p_time_precision": 1,
        }
    )
    return timer
