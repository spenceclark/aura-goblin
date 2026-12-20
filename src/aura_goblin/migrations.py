"""Tested schema migrations from internal version 78 to 94.

A port of the pinned `Modernize.lua` steps 79 to 93 and its unconditional Cooldown
Manager alias migration (`CooldownViewerTrigger.lua`). The Lua harness runs the pinned
`Private.Modernize` on synthetic fixtures for every step and compares the results.
Older schemas are reported as unknown rather than guessed. Migration works on a copy and
never changes a display's identity, so it is kept separate from behaviour rebuilds.
"""

from collections.abc import Mapping

from .compatibility import PACK
from .serialization import AuraError, MutableTable, Table, Value

FLOOR = 78
TARGET = PACK.schema_version


def _mutable(value: Value) -> Value:
    if isinstance(value, Mapping):
        return {key: _mutable(child) for key, child in value.items()}
    return value


def _truthy(value: Value | None) -> bool:
    """Lua treats every value except nil and false as true."""
    return value is not None and value is not False


def _list(table: Value | None) -> list[MutableTable]:
    """Lua's ipairs: consecutive integer keys from 1, stopping at the first gap."""
    rows: list[MutableTable] = []
    if not isinstance(table, dict):
        return rows
    index = 1
    while index in table:
        row = table[index]
        if not isinstance(row, dict):
            # Modernize indexes each entry, so a non-table entry fails in game too.
            raise AuraError("Unexpected list entry. This schema needs manual review.")
        rows.append(row)
        index += 1
    return rows


def _triggers(data: MutableTable) -> list[MutableTable]:
    result: list[MutableTable] = []
    for entry in _list(data.get("triggers")):
        trigger = entry.get("trigger")
        if isinstance(trigger, dict):
            result.append(trigger)
        elif trigger is not None:
            raise AuraError("Unexpected trigger entry. This schema needs manual review.")
    return result


def _changes(data: MutableTable) -> list[MutableTable]:
    changes: list[MutableTable] = []
    for condition in _list(data.get("conditions")):
        if not isinstance(condition.get("changes"), dict):
            raise AuraError("A condition without changes needs manual review.")
        changes.extend(_list(condition["changes"]))
    return changes


def _move(row: MutableTable, old: str, new: str) -> None:
    # `row[new] = row[old]; row[old] = nil` also clears `new` when `old` is absent.
    if old in row:
        row[new] = row.pop(old)
    else:
        row.pop(new, None)


def _rename_subregion_keys(
    data: MutableTable, conversions: Mapping[str, Mapping[str, str]]
) -> None:
    for region in _list(data.get("subRegions")):
        kind = region.get("type")
        if isinstance(kind, str) and kind in conversions:
            for old, new in conversions[kind].items():
                _move(region, old, new)


def _rename_sounds(data: MutableTable, addons: tuple[str, ...]) -> None:
    def fix(sound: str) -> str:
        for addon in addons:
            for folder in ("AddOns", "Addons"):
                prefix = f"Interface\\{folder}\\{addon}\\"
                if sound.startswith(prefix):
                    return "Interface\\AddOns\\ForeverAuras\\" + sound[len(prefix) :]
        return sound

    actions = data.get("actions")
    for when in ("start", "finish"):
        # Modernize indexes data.actions directly. Import validation supplies it.
        entry = actions.get(when) if isinstance(actions, dict) else None
        if isinstance(entry, dict) and isinstance(entry.get("sound"), str):
            entry["sound"] = fix(str(entry["sound"]))
    for change in _changes(data):
        if change.get("property") == "sound":
            value = change.get("value")
            if not isinstance(value, dict):
                raise AuraError("A sound change without settings needs manual review.")
            if isinstance(value.get("sound"), str):
                value["sound"] = fix(str(value["sound"]))


def _step_79(data: MutableTable) -> None:
    for trigger in _triggers(data):
        if trigger.get("type") == "unit" and trigger.get("event") == "Unit Characteristics":
            if _truthy(trigger.get("use_ignoreDead")):
                if trigger.get("unit") in ("group", "raid", "party"):
                    trigger["use_dead"] = False
                else:
                    trigger.pop("use_dead", None)
            trigger.pop("use_ignoreDead", None)


def _step_80(data: MutableTable) -> None:
    _rename_subregion_keys(
        data,
        {
            "subborder": {"border_anchor": "anchor_area"},
            "subglow": {"glow_anchor": "anchor_area"},
            "subtext": {"text_anchorPoint": "anchor_point"},
        },
    )


def _step_81(data: MutableTable) -> None:
    rename = {"progressSources": "progressSource"}
    _rename_subregion_keys(
        data, {kind: rename for kind in ("sublineartexture", "subcirculartexture", "substopmotion")}
    )


def _step_82(data: MutableTable) -> None:
    for option in _list(data.get("authorOptions")):
        if option.get("type") == "header":
            option.pop("noMerge", None)


def _step_83(data: MutableTable) -> None:
    for change in _changes(data):
        if change.get("property") == "cooldownText":
            change["property"] = "cooldownTextDisabled"


def _step_84(data: MutableTable) -> None:
    timers = ("Boss Mod Timer", "BigWigs Timer", "DBM Timer")
    for trigger in _triggers(data):
        if (
            trigger.get("type") == "addons"
            and trigger.get("event") in timers
            and not (_truthy(trigger.get("use_message")) or _truthy(trigger.get("use_spellId")))
        ):
            trigger["use_isBarEnabled"] = True


def _step_85(data: MutableTable) -> None:
    events = ("Unit Characteristics", "Health", "Power", "Alternate Power", "Cast")
    for trigger in _triggers(data):
        if trigger.get("type") == "unit" and trigger.get("event") in events:
            mark = trigger.get("raidMarkIndex")
            if isinstance(mark, int | float) and not isinstance(mark, bool):
                trigger["raidMarkIndex"] = {"single": mark}
            if trigger.get("use_raidMarkIndex") is False:
                trigger.pop("use_raidMarkIndex")


def _step_86(data: MutableTable) -> None:
    for region in _list(data.get("subRegions")):
        if region.get("type") == "submodel":
            _move(region, "bar_model_clip", "bar_model_attach")
            if _truthy(region.get("bar_model_attach")):
                region["bar_model_stretch"] = True


def _step_87(data: MutableTable) -> None:
    for change in _changes(data):
        if change.get("property") == "icon_visible":
            change["property"] = "icon"


def _step_88(data: MutableTable) -> None:
    _rename_sounds(data, ("WeakAuras",))


def _step_89(data: MutableTable) -> None:
    _rename_sounds(data, ("M33Auras", "WeakAuras"))


def _step_90(data: MutableTable) -> None:
    if data.get("regionType") == "aurabar":
        data["toolTipArea"] = "ICON"


STEPS = {
    79: _step_79,
    80: _step_80,
    81: _step_81,
    82: _step_82,
    83: _step_83,
    84: _step_84,
    85: _step_85,
    86: _step_86,
    87: _step_87,
    88: _step_88,
    89: _step_89,
    90: _step_90,
}


def _cooldown_manager(trigger: MutableTable) -> None:
    if trigger.get("type") == "cdm":
        if trigger.get("event") == "Blizzard CDM Utility":
            trigger["event"] = "Blizzard Cooldown Manager"
            trigger["cdmSource"] = "cooldown"
        trigger.pop("cdmUseTotal", None)


def needs_migration(row: Table) -> bool:
    version = row.get("internalVersion", 0)
    return isinstance(version, int) and version < TARGET


def migrate(row: Table) -> MutableTable:
    """Return a migrated copy of one display. Raise for versions outside the tested range."""
    version = row.get("internalVersion", 0)
    if isinstance(version, bool) or not isinstance(version, int):
        raise AuraError("Invalid internal schema version.")
    if version > TARGET:
        raise AuraError(f"Schema {version} is newer than supported schema {TARGET}.")
    data = _mutable(row)
    assert isinstance(data, dict)
    if version < TARGET:
        if version < FLOOR:
            raise AuraError(
                f"Schema {version} predates the tested migrations, which start at {FLOOR}. "
                "Export it again from a newer addon or import it in game first."
            )
        # Steps 93 and 94 only affect Modern (secretAura) triggers, which predate neither.
        if any(trigger.get("type") == "secretAura" for trigger in _triggers(data)):
            raise AuraError("A Modern trigger with an older schema needs manual review.")
        for step, run in STEPS.items():
            if version < step:
                run(data)
    for trigger in _triggers(data):
        _cooldown_manager(trigger)
    data["internalVersion"] = max(version, TARGET)
    return data
