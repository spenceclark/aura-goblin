"""Per-display conversion findings and approved partial copies.

Nothing here runs or sends imported code. A WeakAuras display is never carried over as is:
its schema numbers overlap the ones ForeverAuras uses for its own migrations, so only a
display rebuilt from a tested template survives. A ForeverAuras display of the pinned
version is kept when it has no custom code at all.
"""

import hashlib
import json
import re
import secrets
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from .candidate import expiry_icon
from .codec import ALPHABET, encode
from .compatibility import PACK
from .copies import frame_targets, make_copy, records
from .custom_code import findings as code_findings
from .document import GROUPS, Document, inspect
from .editing import Visibility, as_table, edit_icon
from .groups import Node, nodes, validate_group
from .provenance import provenance
from .serialization import AuraError, MutableTable, Table, Value

type Verdict = Literal["keep", "rebuild", "choose", "unsupported", "unknown"]
type Choice = Literal["keep", "rebuild", "omit"]

MAX_DISPLAYS = 128
MAX_REASONS = 10
OPTIONS: dict[Verdict, tuple[Choice, ...]] = {
    "keep": ("keep", "omit"),
    "rebuild": ("rebuild", "omit"),
    "choose": ("rebuild", "omit"),
    "unsupported": ("omit",),
    "unknown": ("omit",),
}
type Show = Literal["active", "missing", "always"]
_SHOW: dict[str, Show] = {
    "showOnActive": "active",
    "showOnMissing": "missing",
    "showAlways": "always",
}
# Extra WeakAuras triggers whose behaviour a rebuilt icon drops, described in plain words.
_DROPPABLE: dict[tuple[Value | None, Value | None], str] = {
    ("unit", "Conditions"): "Player state conditions (alive, in combat and similar)"
}


class ChildFinding(BaseModel):
    model_config = ConfigDict(frozen=True)
    node: str
    label: str
    region: str
    container: bool
    verdict: Verdict
    reasons: list[str] = Field(max_length=MAX_REASONS)
    depends_on: list[str]
    options: list[Choice]
    # Omitting this display also requires omitting these: members and dependents, transitively.
    forces: list[str] = []


class Conversion(BaseModel):
    model_config = ConfigDict(frozen=True)
    provenance: Literal["foreverauras", "weakauras", "unknown"]
    findings: list[ChildFinding] = Field(max_length=MAX_DISPLAYS)
    counts: dict[str, int]
    blocked: str | None
    review_id: str


class Result(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    paste: str = Field(min_length=1, max_length=262144)
    omitted: list[str] = Field(max_length=MAX_DISPLAYS)
    rebuilt: list[str] = Field(max_length=MAX_DISPLAYS)


class ConvertRequest(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    paste: str = Field(min_length=1, max_length=262144)
    review_id: str = Field(pattern="^[a-f0-9]{64}$")
    choices: dict[str, Choice] = Field(max_length=MAX_DISPLAYS)


class _Rebuild(BaseModel):
    model_config = ConfigDict(frozen=True)
    spell_ids: tuple[int, ...]
    target: bool
    own_only: bool
    show: Show
    player_class: str | None


def _parents(doc: Document, tree: tuple[Node, ...]) -> dict[str, str | None]:
    """Node id of each display's container. Flat 1421 exports may omit parent links."""
    by_name = {node.display.name: node.id for node in tree}
    parents: dict[str, str | None] = {}
    for node in tree:
        if node.position == 0:
            parents[node.id] = None
        elif node.display.parent is not None:
            if node.display.parent not in by_name:
                raise AuraError("A display's group is missing from this export.")
            parents[node.id] = by_name[node.display.parent]
        elif doc.transmission < 2000:
            parents[node.id] = "node_1"
        else:
            raise AuraError("A nested group member has no parent link.")
    return parents


def _code(doc: Document) -> dict[int, list[tuple[str, str]]]:
    """(status, message) per record position, from the custom code scanner."""
    found: dict[int, list[tuple[str, str]]] = {}
    for finding in code_findings(doc):
        position = 0
        if finding.path.startswith("c["):
            position = int(finding.path[2 : finding.path.index("]")])
        found.setdefault(position, []).append((finding.status, finding.message))
    return found


def _int_ids(values: Value | None) -> tuple[int, ...] | None:
    if not isinstance(values, Mapping) or not values:
        return None
    ids: list[int] = []
    for value in values.values():
        text = str(value).strip()
        if not text.isdigit() or not 0 < int(text) < 10_000_000:
            return None
        ids.append(int(text))
    return tuple(dict.fromkeys(ids))


# Fields of a WeakAuras aura2 trigger that the rebuilt icon honours, or that WeakAuras
# ignores for this trigger type (leftovers from the generic trigger editor).
_AURA_FIELDS = frozenset(
    {
        "type",
        "unit",
        "debuffType",
        "matchesShowOn",
        "useExactSpellId",
        "auraspellids",
        "ownOnly",
        "useName",
        "auranames",
        "names",
        "spellIds",
        "event",
        "subeventPrefix",
        "subeventSuffix",
        "spellName",
        "realSpellName",
        "use_spellName",
        "genericShowOn",
        "use_genericShowOn",
        "use_unit",
        "use_class",
        "class",
        "use_track",
    }
)
_LOAD_IGNORED = frozenset({"use_class", "use_never"})
_POSITION = {"anchorFrameType": "SCREEN", "anchorPoint": "CENTER", "selfPoint": "CENTER"}
_FIELD = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,39}")


def _field_list(keys: list[str]) -> str:
    shown = [k for k in keys if _FIELD.fullmatch(k)][:4]
    more = len(keys) - len(shown)
    return ", ".join(shown) + (f" and {more} more" if more > 0 else "")


def position_losses(row: Table) -> list[str]:
    """Placement the rebuilt group or icon does not reproduce."""
    moved = [key for key, value in _POSITION.items() if row.get(key, value) != value]
    scale = row.get("scale", 1)
    if moved or scale not in (1, 1.0):
        return ["Its anchoring or scale differs from the template, so its position may differ."]
    return []


def _load(row: Table) -> tuple[str | None, list[str]]:
    """The single class the icon loads for, and the load settings that are not carried over.

    A WeakAuras multiselect is off when nil, single when true and multiple when false;
    a tristate false means "not". Either way a present false still filters.
    """
    load = as_table(row.get("load"))
    # Lua tables hold no nil, so any present use_ key filters.
    other = sorted(
        key[4:]
        for key in load
        if isinstance(key, str) and key.startswith("use_") and key not in _LOAD_IGNORED
    )
    losses = (
        [f"Load settings other than class are not carried over: {_field_list(other)}."]
        if other
        else []
    )
    if load.get("use_never") is True:
        losses.append("It is set to never load.")
    mode = load.get("use_class")
    if mode is None:
        return None, losses
    chosen = as_table(load.get("class"))
    single = chosen.get("single")
    if mode is True and isinstance(single, str) and single.isupper():
        return single, losses
    picked = [k for k in as_table(chosen.get("multi")) if isinstance(k, str)]
    if mode is False and len(picked) == 1 and picked[0].isupper():
        return picked[0], losses
    return None, [*losses, "Its class load setting is not carried over."]


_PROPERTIES = {
    "color": "colour",
    "desaturate": "greying",
    "alpha": "transparency",
    "sound": "sound",
    "glow": "glow",
    "inverse": "inverse",
    "chat": "chat message",
}


def _conditions(row: Table) -> str:
    """Name the condition effects that are lost in plain words. Values never leave."""
    effects: list[str] = []
    for condition in as_table(row.get("conditions")).values():
        for change in as_table(as_table(condition).get("changes")).values():
            prop = as_table(change).get("property")
            word = _PROPERTIES.get(prop, "other") if isinstance(prop, str) else "other"
            if prop == "sub.1.glow" or (isinstance(prop, str) and prop.endswith("glow")):
                word = "glow"
            if word not in effects:
                effects.append(word)
    if not effects:
        return "Its conditions are not carried over."
    return "Its conditions (" + ", ".join(effects[:5]) + " changes) are not carried over."


def _buff_rebuild(row: Table, stored_code: bool) -> tuple[_Rebuild | None, list[str], list[str]]:
    """A WeakAuras buff or debuff icon that maps onto the tested Modern icon template.

    Returns the plan, what the rebuilt icon drops and plain notes about it.
    """
    if row.get("regionType") != "icon":
        return None, [], ["No tested ForeverAuras equivalent for this kind of display yet."]
    triggers = as_table(row.get("triggers"))
    auras: list[Table] = []
    losses: list[str] = []
    for key, entry in triggers.items():
        if not isinstance(key, int):
            continue
        trigger = as_table(as_table(entry).get("trigger"))
        kind = (trigger.get("type"), trigger.get("event"))
        if trigger.get("type") == "aura2":
            auras.append(trigger)
        elif kind in _DROPPABLE:
            losses.append(_DROPPABLE[kind] + " are not carried over.")
        else:
            return None, [], ["One of its triggers has no tested ForeverAuras equivalent yet."]
    if len(auras) != 1:
        return None, [], ["Only an icon with exactly one buff or debuff trigger can be rebuilt."]
    aura = auras[0]
    unit, kind = aura.get("unit"), aura.get("debuffType")
    if (unit, kind) not in (("player", "HELPFUL"), ("target", "HARMFUL")):
        return None, [], ["Only player buffs and target debuffs can be rebuilt."]
    ids = _int_ids(aura.get("auraspellids")) if aura.get("useExactSpellId") is True else None
    if ids is None or aura.get("useName"):
        return None, [], ["It matches spells by name. Rebuilding needs exact spell IDs only."]
    unknown = sorted(
        str(k)
        for k, v in aura.items()
        if k not in _AURA_FIELDS
        and v not in (None, False, "", 0)
        and v != {}
        # ForeverAuras' editor marks its older Aura trigger as readable tracking.
        and (k, v) != ("auraTracking", "readable")
    )
    if unknown:
        return (
            None,
            [],
            [f"It uses aura options with no tested equivalent: {_field_list(unknown)}."],
        )
    owner = aura.get("ownOnly")
    if owner is False:
        return None, [], ["It tracks auras cast by others only, which has no tested equivalent."]
    show = _SHOW.get(str(aura.get("matchesShowOn", "showOnActive")))
    if show is None:
        return None, [], ["Its show setting has no tested equivalent."]
    if next(frame_targets(row), None) is not None:
        losses.append("Its anchor to or glow on another display is not carried over.")
    player_class, load_losses = _load(row)
    losses.extend(load_losses)
    if as_table(row.get("conditions")):
        losses.append(_conditions(row))
    actions = as_table(row.get("actions"))
    if any(
        isinstance(k, str) and k.startswith("do_") and k != "do_custom" and v is True
        for phase in ("start", "finish")
        for k, v in as_table(actions.get(phase)).items()
    ):
        losses.append("Its sounds, messages or glows on show and hide are not carried over.")
    losses.extend(position_losses(row))
    notes = [
        "Rebuilt as a Modern aura icon for spell "
        + ", ".join(str(i) for i in ids[:4])
        + (" and more" if len(ids) > 4 else "")
        + {
            "active": " shown while active",
            "missing": " shown while missing",
            "always": " always shown",
        }[show]
        + (", cast by you." if owner else ", from any caster."),
        "Uses the template's look, not the original styling.",
    ]
    if stored_code:
        notes.append("Unused stored code is not carried over.")
    if show != "missing":
        notes.append("Adds a glow when under 5 seconds remain.")
    rebuild = _Rebuild(
        spell_ids=ids,
        target=unit == "target",
        own_only=owner is True,
        show=show,
        player_class=player_class,
    )
    return rebuild, losses, notes


def _old_aura_rebuild(row: Table) -> tuple[_Rebuild | None, list[str], list[str]]:
    """A ForeverAuras icon on the older Aura trigger, which cannot read auras in combat."""
    triggers = as_table(row.get("triggers"))
    if not any(
        as_table(as_table(t).get("trigger")).get("type") == "aura2"
        for k, t in triggers.items()
        if isinstance(k, int)
    ):
        return None, [], []
    if next(frame_targets(row), None) is not None:
        return None, [], []
    rebuild, losses, notes = _buff_rebuild(row, False)
    if rebuild is None:
        return None, [], []
    # The rebuilt row keeps the original placement.
    placement = set(position_losses(row))
    losses = [loss for loss in losses if loss not in placement]
    notes.insert(
        1,
        "It uses the older Aura trigger, which can miss auras the game hides in combat. Keep it to leave it as is.",
    )
    return rebuild, losses, notes


def _assess(doc: Document) -> tuple[Conversion, dict[str, _Rebuild]]:
    source = provenance(doc)
    tree = nodes(doc)
    if len(tree) > MAX_DISPLAYS:
        raise AuraError(f"Conversion supports up to {MAX_DISPLAYS} displays.")
    _parents(doc, tree)  # Reject broken hierarchies before reporting.
    code = _code(doc)
    names = {node.display.name: node.id for node in tree}
    rebuilds: dict[str, _Rebuild] = {}
    result: list[ChildFinding] = []
    for node in tree:
        container = node.display.region in GROUPS
        row = node.data
        reasons: list[str] = []
        depends: list[str] = []
        for target in frame_targets(row):
            if target in names:
                depends.append(names[target])
            else:
                reasons.append("Anchored to or glows a display outside this export.")
        found = code.get(node.position, [])
        active = [message for status, message in found if status == "configured"]
        verdict: Verdict
        if source == "unknown":
            verdict = "unknown"
            reasons.append("The exporting addon version is not one this tool recognises.")
        elif source == "foreverauras":
            if found:
                verdict = "unsupported"
                reasons.extend(dict.fromkeys(message for _, message in found))
            elif (
                doc.addon_version in PACK.accepted
                and node.display.internal_version == PACK.schema_version
            ):
                rebuild, losses, notes = _old_aura_rebuild(row)
                if rebuild is None:
                    verdict = "keep"
                    reasons.append("No custom code. Carried over unchanged.")
                else:
                    rebuilds[node.id] = rebuild
                    verdict = "choose" if losses else "rebuild"
                    reasons[:0] = losses
                    reasons.extend(notes)
            else:
                verdict = "unknown"
                reasons.append(
                    "Exported by an older ForeverAuras version. Re-export it from 1.4.73."
                )
        elif container:
            if active:
                verdict = "unsupported"
                reasons.extend(dict.fromkeys(active))
            elif node.display.region == "dynamicgroup":
                verdict = "unknown"
                reasons.append("Dynamic group layouts are not rebuilt yet.")
            else:
                losses = position_losses(row)
                verdict = "choose" if losses else "rebuild"
                reasons.extend(losses)
                reasons.append("Rebuilt as a plain group at the same offset.")
                if node.position:
                    reasons.append("Its members move into the top group, keeping their positions.")
        elif active:
            verdict = "unsupported"
            reasons.append("Custom Lua: it is not run, converted or sent to a model.")
            reasons.extend(dict.fromkeys(active))
        else:
            rebuild, losses, notes = _buff_rebuild(row, bool(found))
            # Losses first, so a capped list never hides one.
            reasons[:0] = losses
            reasons.extend(notes)
            if rebuild is None:
                verdict = "unknown"
            else:
                rebuilds[node.id] = rebuild
                verdict = "choose" if losses else "rebuild"
        allowed = OPTIONS[verdict]
        if source == "foreverauras" and node.id in rebuilds:
            allowed = ("rebuild", "keep", "omit")
        options: list[Choice] = [o for o in allowed if node.position or o != "omit"]
        result.append(
            ChildFinding(
                node=node.id,
                label=node.label,
                region=node.display.region,
                container=container,
                verdict=verdict,
                reasons=[r[:200] for r in dict.fromkeys(reasons)][:MAX_REASONS],
                depends_on=depends,
                options=options,
            )
        )
    result = _with_forces(result, _parents(doc, tree))
    root = result[0]
    blocked = None
    if not root.container:
        blocked = "Convert a group. Single displays use the rebuild offer on the inspection report."
    elif not root.options:
        blocked = f"The top group cannot be carried over: {root.reasons[0] if root.reasons else root.verdict}"
    else:
        forced = {f.node for f in result[1:] if f.options == ["omit"]}
        for finding in result[1:]:
            if finding.node in forced:
                forced.update(finding.forces)
        if all(f.node in forced for f in result[1:] if not f.container):
            blocked = "No display in this group can be carried over, so there is nothing to copy."
    counts: dict[str, int] = {}
    for finding in result:
        counts[finding.verdict] = counts.get(finding.verdict, 0) + 1
    digest = hashlib.sha256(
        (
            PACK.id + doc.paste + json.dumps([f.model_dump() for f in result], sort_keys=True)
        ).encode()
    ).hexdigest()
    conversion = Conversion(
        provenance=source, findings=result, counts=counts, blocked=blocked, review_id=digest
    )
    return conversion, rebuilds


def _with_forces(result: list[ChildFinding], parents: dict[str, str | None]) -> list[ChildFinding]:
    direct: dict[str, set[str]] = {f.node: set() for f in result}
    for finding in result:
        parent = parents[finding.node]
        if parent is not None:
            direct[parent].add(finding.node)
        for target in finding.depends_on:
            direct[target].add(finding.node)
    order = {f.node: i for i, f in enumerate(result)}
    updated: list[ChildFinding] = []
    for finding in result:
        seen: set[str] = set()
        stack = list(direct[finding.node])
        while stack:
            node = stack.pop()
            if node not in seen and node != finding.node:
                seen.add(node)
                stack.extend(direct[node])
        forces = sorted(seen, key=order.__getitem__)
        updated.append(finding.model_copy(update={"forces": forces}))
    return updated


def assess(doc: Document) -> Conversion:
    return _assess(doc)[0]


def _check_choices(
    conversion: Conversion, parents: dict[str, str | None], choices: Mapping[str, Choice]
) -> set[str]:
    if conversion.blocked:
        raise AuraError(conversion.blocked)
    by_id = {f.node: f for f in conversion.findings}
    expected = {f.node for f in conversion.findings[1:]}
    if set(choices) != expected:
        raise AuraError("Choose keep, rebuild or omit for every display before converting.")
    for node, choice in choices.items():
        if choice not in by_id[node].options:
            raise AuraError(f"{by_id[node].label} cannot be set to {choice}.")
    omitted = {node for node, choice in choices.items() if choice == "omit"}
    problems: list[str] = []
    for node in sorted(expected - omitted, key=lambda n: int(n.split("_")[1])):
        parent = parents[node]
        if parent in omitted:
            problems.append(f"{by_id[node].label} is inside omitted {by_id[parent].label}.")
        lost = [by_id[d].label for d in by_id[node].depends_on if d in omitted]
        if lost:
            problems.append(f"{by_id[node].label} is anchored to or glows {', '.join(lost)}.")
    if problems:
        more = f" ({len(problems) - 5} more)" if len(problems) > 5 else ""
        raise AuraError(
            "Omit these too or keep what they depend on: " + " ".join(problems[:5]) + more
        )
    survivors = [f for f in conversion.findings[1:] if f.node not in omitted and not f.container]
    if not survivors:
        raise AuraError("Every display would be omitted, so there is nothing to copy.")
    return omitted


def _fresh_uid(taken: set[str]) -> str:
    while (uid := "".join(secrets.choice(ALPHABET) for _ in range(11))) in taken:
        pass
    taken.add(uid)
    return uid


def _converted_name(name: str, taken: set[str]) -> str:
    base = name[:120] + " (converted)"
    candidate, number = base, 2
    while candidate in taken:
        candidate = f"{base[:-1]} {number})"
        number += 1
    taken.add(candidate)
    return candidate


def _offset(row: Table, key: str) -> float:
    value = row.get(key, 0)
    return float(value) if isinstance(value, int | float) and not isinstance(value, bool) else 0.0


def _number(value: float) -> int | float:
    return int(value) if value == int(value) else value


def _build_icon(node: Node, plan: _Rebuild) -> MutableTable:
    """A tested Modern icon at the source display's size."""
    made = as_table(
        inspect(
            expiry_icon(
                node.display.name,
                plan.player_class,
                plan.spell_ids,
                own_only=plan.own_only,
                target=plan.target,
            )
        ).original["d"]
    )
    if plan.show != "active":
        made = edit_icon(made, (Visibility(op="set_visibility", mode=plan.show),))
    icon: MutableTable = dict(made)
    width, height = node.data.get("width"), node.data.get("height")
    if isinstance(width, int | float) and isinstance(height, int | float) and width > 0 < height:
        icon["width"], icon["height"] = width, height
    return icon


def _rebuild_weakauras(
    doc: Document,
    tree: tuple[Node, ...],
    parents: dict[str, str | None],
    omitted: set[str],
    rebuilds: dict[str, _Rebuild],
) -> str:
    taken = {d.name for d in doc.displays}
    uids = {d.uid for d in doc.displays if d.uid}
    by_id = {node.id: node for node in tree}
    root = tree[0]
    group_name = _converted_name(root.display.name, taken)
    group: MutableTable = {
        "id": group_name,
        "uid": _fresh_uid(uids),
        "internalVersion": PACK.schema_version,
        "tocversion": PACK.interface,
        "regionType": "group",
        "anchorFrameType": "SCREEN",
        "anchorPoint": "CENTER",
        "selfPoint": "CENTER",
        "xOffset": _number(_offset(root.data, "xOffset")),
        "yOffset": _number(_offset(root.data, "yOffset")),
        "load": {},
        "triggers": {},
        "conditions": {},
        "actions": {"init": {}, "start": {}, "finish": {}},
        "animation": {phase: {"type": "none"} for phase in ("start", "main", "finish")},
        "information": {},
    }
    children: MutableTable = {}
    for node in tree[1:]:
        if node.id in omitted or node.id not in rebuilds:
            continue
        plan = rebuilds[node.id]
        x, y = _offset(node.data, "xOffset"), _offset(node.data, "yOffset")
        parent = parents[node.id]
        while parent is not None and parent != "node_1":
            x += _offset(by_id[parent].data, "xOffset")
            y += _offset(by_id[parent].data, "yOffset")
            parent = parents[parent]
        icon = _build_icon(node, plan)
        icon.update(
            {
                "id": _converted_name(node.display.name, taken),
                "uid": _fresh_uid(uids),
                "xOffset": _number(x),
                "yOffset": _number(y),
            }
        )
        children[len(children) + 1] = icon
    # Flat 1421 exports carry no parent links; ForeverAuras rebuilds them on import
    # (Transmission.lua).
    return encode({"m": "d", "v": 1421, "s": PACK.addon, "d": group, "c": children})


def _strip_foreverauras(
    doc: Document, tree: tuple[Node, ...], omitted: set[str], rebuilt: Mapping[str, _Rebuild]
) -> str:
    gone = {node.display.name for node in tree if node.id in omitted}
    kept: list[MutableTable] = []
    for node, row in zip(tree, records(doc.original), strict=True):
        if node.id in omitted:
            continue
        updated: MutableTable = dict(row)
        if node.id in rebuilt:
            # Keep identity and placement; make_copy gives the copy fresh ones.
            updated = _build_icon(node, rebuilt[node.id])
            for key in ("id", "uid", "parent", "xOffset", "yOffset", *_POSITION):
                if key in row:
                    updated[key] = row[key]
        children = row.get("controlledChildren")
        if isinstance(children, Mapping):
            survivors = [name for name in children.values() if name not in gone]
            updated["controlledChildren"] = dict(enumerate(survivors, 1))
        hybrid = row.get("sortHybridTable")
        if isinstance(hybrid, Mapping):
            updated["sortHybridTable"] = {k: v for k, v in hybrid.items() if k not in gone}
        kept.append(updated)
    # A 2000 export needs a subgroup. Without one, write the flat 1421 shape, whose links
    # ForeverAuras rebuilds on import (Transmission.lua).
    nested = any(row.get("regionType") in GROUPS for row in kept[1:])
    if not nested:
        kept[0].pop("controlledChildren", None)
        for row in kept[1:]:
            row.pop("parent", None)
    envelope: MutableTable = {
        "m": "d",
        "v": doc.transmission if nested else 1421,
        "s": PACK.addon,
        "d": kept[0],
        "c": dict(enumerate(kept[1:], 1)),
    }
    return encode(envelope)


def convert(doc: Document, choices: Mapping[str, Choice], review_id: str) -> Result:
    """Build the approved partial copy. The original export is never changed."""
    conversion, rebuilds = _assess(doc)
    if review_id != conversion.review_id:
        raise AuraError("Review this exact import again before converting.")
    tree = nodes(doc)
    parents = _parents(doc, tree)
    omitted = _check_choices(conversion, parents, choices)
    labels = {node.id: node.label for node in tree}
    if conversion.provenance == "weakauras":
        paste = _rebuild_weakauras(doc, tree, parents, omitted, rebuilds)
        result = inspect(paste)
    else:
        chosen = {n: plan for n, plan in rebuilds.items() if choices.get(n) == "rebuild"}
        result = make_copy(inspect(_strip_foreverauras(doc, tree, omitted, chosen)))
    validate_group(result)
    # Recheck references after omissions: nothing may point at an omitted display.
    names = {d.name for d in result.displays}
    for row in records(result.original):
        parent = row.get("parent")
        if isinstance(parent, str) and parent not in names:
            raise AuraError("A kept display lost its group.")
    rebuilt = [labels[n] for n in rebuilds if choices.get(n) == "rebuild"]
    return Result(
        paste=result.paste,
        omitted=[labels[n] for n in sorted(omitted, key=lambda n: int(n.split("_")[1]))],
        rebuilt=rebuilt,
    )
