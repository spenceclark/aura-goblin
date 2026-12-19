"""Synthetic WeakAuras-style displays that exercise each tested schema migration step.

Shared by the pytest expectations and the pinned Lua Modernize comparison.
"""

SOUND = "Interface\\AddOns\\WeakAuras\\Media\\Sounds\\x.ogg"
OLD_SOUND = "Interface\\Addons\\M33Auras\\y.ogg"


def _row(name: str, version: int, **fields):
    row = {
        "id": "Migration " + name,
        "uid": ("mig" + name + "0000000000")[:11],
        "regionType": "icon",
        "internalVersion": version,
        "width": 40,
        "height": 40,
        "load": {},
        "conditions": {},
        "subRegions": {},
        "actions": {"init": {}, "start": {}, "finish": {}},
        "triggers": {"activeTriggerMode": -10},
    }
    row.update(fields)
    return row


def _triggers(*triggers):
    table = {i: {"trigger": trigger, "untrigger": {}} for i, trigger in enumerate(triggers, 1)}
    return {**table, "activeTriggerMode": -10}


FEATURES = {
    79: dict(
        triggers=_triggers(
            {
                "type": "unit",
                "event": "Unit Characteristics",
                "unit": "party",
                "use_ignoreDead": True,
            },
            {
                "type": "unit",
                "event": "Unit Characteristics",
                "unit": "target",
                "use_ignoreDead": True,
                "use_dead": True,
            },
        )
    ),
    80: dict(
        subRegions={
            1: {"type": "subborder", "border_anchor": "bar"},
            2: {"type": "subglow", "anchor_area": "fg"},
            3: {"type": "subtext", "text_anchorPoint": "CENTER"},
        }
    ),
    81: dict(subRegions={1: {"type": "sublineartexture", "progressSources": {1: -1, 2: ""}}}),
    82: dict(
        authorOptions={
            1: {"type": "header", "noMerge": True},
            2: {"type": "toggle", "noMerge": True},
        }
    ),
    83: dict(
        conditions={
            1: {
                "check": {"trigger": 1, "variable": "show", "value": 1},
                "changes": {1: {"property": "cooldownText", "value": True}},
            }
        }
    ),
    84: dict(
        triggers=_triggers(
            {"type": "addons", "event": "DBM Timer"},
            {"type": "addons", "event": "BigWigs Timer", "use_message": True},
        )
    ),
    85: dict(
        triggers=_triggers(
            {"type": "unit", "event": "Health", "raidMarkIndex": 3, "use_raidMarkIndex": False}
        )
    ),
    86: dict(subRegions={1: {"type": "submodel", "bar_model_clip": True}}),
    87: dict(
        conditions={
            1: {
                "check": {"trigger": 1, "variable": "show", "value": 0},
                "changes": {1: {"property": "icon_visible", "value": False}},
            }
        }
    ),
    88: dict(
        actions={
            "init": {},
            "start": {"do_sound": True, "sound": SOUND},
            "finish": {"do_sound": True, "sound": OLD_SOUND},
        },
        conditions={
            1: {
                "check": {"trigger": 1, "variable": "show", "value": 1},
                "changes": {
                    1: {"property": "sound", "value": {"sound": SOUND, "sound_type": "Play"}}
                },
            }
        },
    ),
    90: dict(regionType="aurabar"),
    94: dict(
        triggers=_triggers(
            {"type": "cdm", "event": "Blizzard CDM Utility", "cdmUseTotal": True},
            {"type": "aura2", "unit": "player", "auranames": {1: "Rejuvenation"}},
        )
    ),
}


def cases() -> list[dict]:
    """Each feature just below its own step, then all features together at the floor."""
    rows = [_row(str(step), step - 1, **fields) for step, fields in FEATURES.items()]
    combined = {}
    for fields in FEATURES.values():
        for key, value in fields.items():
            if isinstance(value, dict) and key in combined and key != "actions":
                start = len([k for k in combined[key] if isinstance(k, int)])
                merged = dict(combined[key])
                for index, item in value.items():
                    merged[start + index if isinstance(index, int) else index] = item
                combined[key] = merged
            else:
                combined[key] = value
    combined["regionType"] = "icon"
    rows.append(_row("all", 78, **combined))
    return rows
