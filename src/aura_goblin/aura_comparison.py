"""Read-only estimates of other auras a native duration filter could match."""

import json
from collections import Counter
from typing import Any

from . import aura_filters, catalogue, gamedata
from .duration import TotalDuration
from .editing import PLAYER_DEBUFF_WARNING
from .validation import AuraType


def _compatible(hit: gamedata.Hit, filters: aura_filters.AuraFilters) -> bool:
    """Remove only known conflicts. A missing flag or zero category is inconclusive."""
    kind = hit.dispel_type
    if kind and kind != "none":
        if kind in filters.exclude_dispel_types:
            return False
        if filters.include_dispel_types and kind not in filters.include_dispel_types:
            return False
    return all(
        filters.aura_flags.get(key, value) == value for key, value in (hit.aura_flags or {}).items()
    )


def _bounds(total: TotalDuration) -> tuple[float, float | None]:
    # SecretAuraSingle.GateRange and BlizzardAuraDisplay.RawCandidateFilters.
    seconds = total.seconds
    if total.operator == "<=":
        return 0.001, seconds + 0.05
    return max(0.001, seconds - 0.5), seconds + 0.5 if total.operator == "=" else None


def compare(
    spells: gamedata.Index,
    total: TotalDuration,
    kind: AuraType,
    target: tuple[int, ...] = (),
    filters: aura_filters.AuraFilters | None = None,
) -> dict[str, Any]:
    lower, upper = _bounds(total)
    skip = set(target)
    dispels: Counter[str] = Counter()
    flags: dict[str, Counter[str]] = {}
    examples: dict[str, str] = {}
    conflicts = 0
    excluded = 0
    for hit in spells.ids.values():
        if hit.debuff != (kind == "debuff"):
            continue
        seconds = hit.duration_seconds
        if (
            not isinstance(seconds, float)
            or seconds < lower
            or (upper is not None and seconds > upper)
        ):
            continue
        if hit.id in skip:
            excluded += 1
            continue
        if filters and not _compatible(hit, filters):
            conflicts += 1
            continue
        category = hit.dispel_type or "unknown"
        dispels[category] += 1
        examples.setdefault(category, hit.name)
        for key, value in (hit.aura_flags or {}).items():
            if key in (aura_filters.BUFF_ONLY if kind == "debuff" else aura_filters.DEBUFF_ONLY):
                continue
            flags.setdefault(key, Counter())[str(value).lower()] += 1
    info = spells.aura_info(target)
    result: dict[str, Any] = {
        "pool": "explicit debuff IDs"
        if kind == "debuff"
        else "unclassified spell IDs, not confirmed buffs",
        "match_by_duration": total.model_dump(),
        "fixed_base_seconds": {"min": lower, "max": upper},
        "target_ids_excluded_from_pool": excluded,
        "target_hints": {
            k: info[k] for k in ("dispel_type", "aura_flags", "aura_secrecy_flag") if k in info
        },
        "other_candidate_ids": dispels.total(),
        "by_dispel_type": dict(dispels),
        "by_flag": {k: dict(counts) for k, counts in flags.items()},
        "limits": "Partial index of fixed base durations. Counts are spell IDs, not live matches. Flags overlap. Missing data and 'none' do not prove a property. Confirm uncertain target properties before excluding competing types or flags.",
    }
    if filters:
        result["conflicts_with_selected_properties"] = conflicts
    if kind == "debuff" and info.get("aura_secrecy_flag") != "NeverSecret":
        result["on_player"] = PLAYER_DEBUFF_WARNING
    if info.get("dispel_type") in (None, "none") and not (filters and filters.include_dispel_types):
        typed = sum(dispels[k] for k in aura_filters.DISPELS)
        if typed:
            result["if_target_has_no_dispel_type"] = {
                "exclude_dispel_types": [k for k in aura_filters.DISPELS if dispels[k]],
                "potential_ids_removed": typed,
                "requires_confirmation": True,
            }
    if not target:
        result["target_unknown"] = "The pool may include the intended effect."
    # Complete counts take priority. One short name per class keeps rank families
    # from crowding out other categories. Examples grant no new spell keys.
    samples: dict[str, str] = {}
    result["examples_by_dispel_type"] = samples
    for category, name in examples.items():
        samples[category] = name
        if len(json.dumps(result).encode()) > catalogue.MAX_LOOKUP:
            del samples[category]
    return result


def lookup(
    spells: gamedata.Index,
    icon: dict[str, Any],
    spell: str | None,
    seconds: float | None,
    aura_type: AuraType | None,
) -> dict[str, Any]:
    ids: tuple[int, ...] = ()
    filters = None
    total = None
    if spell is not None:
        key = gamedata.normalize(spell.removeprefix("id/"))
        found = spells.search(key, 1) if key.isdecimal() else spells.names.get(key, [])
        if not found:
            return {"unavailable": "No exact name or ID. Check the intended aura."}
        ids = tuple(hit.id for hit in found)
    elif icon.get("type") in ("aura", "duration_aura"):
        ids = tuple(icon.get("spell_ids", ()))
        aura_type = aura_type or icon["aura_type"]
        if icon.get("match_by_duration"):
            total = TotalDuration.model_validate(icon["match_by_duration"])
        if icon.get("aura_filters") and aura_type == icon["aura_type"]:
            filters = aura_filters.AuraFilters.model_validate(icon["aura_filters"])
    if (
        aura_type is None
        and ids
        and all(
            i in spells.ids and (spells.ids[i].debuff or spells.ids[i].duration_ms == "indefinite")
            for i in ids
        )
        and any(spells.ids[i].debuff for i in ids)
    ):
        aura_type = "debuff"
    if not aura_type:
        return {"unavailable": "Specify buff or debuff. An absent debuff flag is inconclusive."}
    if aura_type == "buff" and ids and all(i in spells.ids and spells.ids[i].debuff for i in ids):
        return {"unavailable": "The client identifies this spell as a debuff."}
    if seconds is not None or total is None:
        value = seconds if seconds is not None else spells.fixed_seconds(ids)
        if value is None:
            return {
                "unavailable": "No single fixed duration. Use the intended ID or observed total seconds."
            }
        total = TotalDuration(operator="=", seconds=value)
    return compare(spells, total, aura_type, ids, filters)
