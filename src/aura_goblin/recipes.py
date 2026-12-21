"""Starter examples built from the same generic filters as custom displays."""

from collections.abc import Callable, Mapping
from functools import partial

from . import layouts
from .codec import encode
from .compatibility import PACK, Recipe, Template
from .document import inspect
from .serialization import AuraError, MutableTable
from .spells import rank_icon, spell_icon
from .validation import AuraType


def _preset(row: Template) -> str:
    target = row.unit == "target"
    aura_type: AuraType = "debuff" if row.filter == "HARMFUL" else "buff"
    if row.families:
        return rank_icon(row.families, target=target, own_only=row.own_only, aura_type=aura_type)
    return spell_icon(row.spell, None, target=target, own_only=row.own_only, aura_type=aura_type)


RECIPES: dict[Recipe, Callable[[], str]] = {
    key: partial(_preset, row) for key, row in PACK.templates.items()
}


def group_preset(key: str) -> str:
    """Build a flat group from reviewed members and their layout overrides."""
    if key not in PACK.groups:
        raise AuraError("Choose a known group preset.")
    preset = PACK.groups[key]
    classes = {PACK.templates[member.preset].player_class for member in preset.members}
    taken: set[str] = set()
    group = layouts.group(
        preset.name,
        preset.x,
        preset.y,
        player_class=classes.pop() if len(classes) == 1 else None,
        taken=taken,
    )
    children: MutableTable = {}
    for i, member in enumerate(preset.members, 1):
        row = PACK.templates[member.preset].model_copy(update={"own_only": member.own_only})
        icon = inspect(_preset(row)).original["d"]
        if not isinstance(icon, Mapping):
            raise AuraError("Invalid group member.")
        settings = icon["blizzardAuraDisplay"]
        if not isinstance(settings, Mapping):
            raise AuraError("Invalid group member settings.")
        children[i] = {
            **icon,
            "id": member.name,
            "yOffset": member.y,
            "uid": layouts.fresh_uid(taken),
            "blizzardAuraDisplay": {**settings, "maxIcons": member.max_icons},
        }
    paste = encode({"m": "d", "v": 1421, "s": PACK.addon, "d": group, "c": children})
    inspect(paste)
    return paste
