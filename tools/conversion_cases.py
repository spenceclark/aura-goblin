"""A synthetic WeakAuras 5.22-style flat group for conversion checks.

It mirrors the shape of a real Classic export: a text display driven by custom Lua, a
player buff icon shown while active, the same buff shown while missing and an icon anchored
to the custom text. Names and code are invented.
"""

from aura_goblin.codec import encode

BUFF = 25780


def _display(name: str, region: str, **fields):
    row = {
        "id": name,
        "uid": (name.replace(" ", "") + "00000000000")[:11],
        "regionType": region,
        "internalVersion": 90,
        "xOffset": 0,
        "yOffset": 0,
        "width": 40,
        "height": 40,
        "load": {"use_class": True, "class": {"single": "PALADIN", "multi": {}}},
        "conditions": {},
        "subRegions": {},
        "actions": {"init": {}, "start": {}, "finish": {}},
        "triggers": {"activeTriggerMode": -10, "disjunctive": "all"},
    }
    row.update(fields)
    return row


def _buff(show: str):
    return {
        "type": "aura2",
        "unit": "player",
        "debuffType": "HELPFUL",
        "useExactSpellId": True,
        "auraspellids": {1: str(BUFF)},
        "useName": False,
        "matchesShowOn": show,
    }


def _alive():
    return {"type": "unit", "event": "Conditions", "unit": "player", "use_alive": True}


def _triggers(*triggers):
    table = {i: {"trigger": t, "untrigger": {}} for i, t in enumerate(triggers, 1)}
    return {**table, "activeTriggerMode": -10, "disjunctive": "all"}


def weakauras_group() -> str:
    group = _display("Fury Pack", "group", xOffset=-200, yOffset=100)
    text = _display(
        "Fury Text",
        "text",
        displayText="%c",
        customText="function() return 'x' end",
        triggers=_triggers({"type": "custom", "custom": "function() return true end"}),
    )
    active = _display(
        "Fury Up", "icon", xOffset=-30, triggers=_triggers(_alive(), _buff("showOnActive"))
    )
    missing = _display(
        "Fury Down", "icon", xOffset=30, triggers=_triggers(_alive(), _buff("showOnMissing"))
    )
    anchored = _display(
        "Fury Badge",
        "icon",
        anchorFrameType="SELECTFRAME",
        anchorFrameFrame="WeakAuras:Fury Text",
        triggers=_triggers(_buff("showOnActive")),
    )
    children = {1: text, 2: active, 3: missing, 4: anchored}
    return encode({"m": "d", "v": 1421, "s": "5.22.1", "d": group, "c": children})
