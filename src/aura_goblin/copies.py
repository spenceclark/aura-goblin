"""Separate copies: fresh names and UIDs with every supported internal reference rewritten.

ForeverAuras 1.4.73 refers to other displays by name in `parent`, `controlledChildren`,
the keys of a dynamic group's `sortHybridTable`, and in frame targets of the form
"WeakAuras:<name>" or "ForeverAuras:<name>" that it resolves with AuraFrameTarget: the
`anchorFrameFrame` of a SELECTFRAME anchor, the `glow_frame` of a FRAMESELECTOR glow in
`actions.start` or `actions.finish`, and the same in a condition's external glow change
(ForeverAuras.lua HandleGlowAction, Conditions.lua). Saved displays never store another
display's UID. A frame target that names a display inside the export is rewritten whatever
its frame type, so a copy never points back at the original.
"""

from collections.abc import Iterator, Mapping

from .codec import encode
from .custom_code import findings
from .document import Document, inspect
from .editing import as_table
from .layouts import fresh_uid
from .serialization import AuraError, MutableTable, Table, Value, equal
from .validation import digits

PREFIXES = ("WeakAuras:", "ForeverAuras:")


def records(original: Table) -> Iterator[Table]:
    yield as_table(original["d"])
    children = as_table(original.get("c", {}))
    for i in range(1, len(children) + 1):
        yield as_table(children[i])


def _target(frame: Value | None) -> str | None:
    if isinstance(frame, str):
        for prefix in PREFIXES:
            if frame.startswith(prefix):
                return frame[len(prefix) :]
    return None


def anchor_target(row: Table) -> str | None:
    if row.get("anchorFrameType") != "SELECTFRAME":
        return None
    return _target(row.get("anchorFrameFrame"))


def _glows(row: Table) -> Iterator[Table]:
    """Tables holding glow_frame_type and glow_frame: actions and external glow changes."""
    actions = row.get("actions")
    if isinstance(actions, Mapping):
        for key in ("start", "finish"):
            action = actions.get(key)
            if isinstance(action, Mapping):
                yield action
    conditions = row.get("conditions")
    if isinstance(conditions, Mapping):
        for condition in conditions.values():
            changes = condition.get("changes") if isinstance(condition, Mapping) else None
            if isinstance(changes, Mapping):
                for change in changes.values():
                    if not isinstance(change, Mapping) or change.get("property") != "glowexternal":
                        continue
                    value = change.get("value")
                    if isinstance(value, Mapping):
                        yield value


def frame_targets(row: Table) -> Iterator[str]:
    """Names of other displays this display anchors to or glows, as ForeverAuras resolves them."""
    if (target := anchor_target(row)) is not None:
        yield target
    for glow in _glows(row):
        target = _target(glow.get("glow_frame"))
        if glow.get("glow_frame_type") == "FRAMESELECTOR" and target is not None:
            yield target


def external_anchors(doc: Document) -> int:
    """Displays anchored to, or glowing, a display that is not part of this export."""
    names = {display.name for display in doc.displays}
    return sum(
        1
        for row in records(doc.original)
        if any(target not in names for target in frame_targets(row))
    )


def _retarget(frame: Value, names: Mapping[str, str]) -> Value:
    target = _target(frame)
    if target is None or target not in names or not isinstance(frame, str):
        return frame
    return frame[: len(frame) - len(target)] + names[target]


def _rename_glows(row: Table, result: MutableTable, names: Mapping[str, str]) -> None:
    def glow(table: Value) -> Value:
        if isinstance(table, Mapping) and "glow_frame" in table:
            updated = dict(table)
            updated["glow_frame"] = _retarget(table["glow_frame"], names)
            return updated
        return table

    actions = row.get("actions")
    if isinstance(actions, Mapping):
        result["actions"] = {
            key: glow(value) if key in ("start", "finish") else value
            for key, value in actions.items()
        }
    conditions = row.get("conditions")
    if isinstance(conditions, Mapping):
        rewritten: MutableTable = {}
        for key, condition in conditions.items():
            changes = condition.get("changes") if isinstance(condition, Mapping) else None
            if isinstance(condition, Mapping) and isinstance(changes, Mapping):
                updated = dict(condition)
                updated["changes"] = {
                    k: {**change, "value": glow(change["value"])}
                    if isinstance(change, Mapping)
                    and change.get("property") == "glowexternal"
                    and "value" in change
                    else change
                    for k, change in changes.items()
                }
                rewritten[key] = updated
            else:
                rewritten[key] = condition
        result["conditions"] = rewritten


def _rename_row(row: Table, names: Mapping[str, str], uids: Mapping[str, str]) -> MutableTable:
    result: MutableTable = dict(row)
    name, uid = row["id"], row.get("uid")
    assert isinstance(name, str)
    result["id"] = names[name]
    if isinstance(uid, str):
        result["uid"] = uids[uid]
    parent = row.get("parent")
    if isinstance(parent, str):
        result["parent"] = names[parent]
    children = row.get("controlledChildren")
    if isinstance(children, Mapping):
        result["controlledChildren"] = {
            key: names[value] if isinstance(value, str) else value
            for key, value in children.items()
        }
    hybrid = row.get("sortHybridTable")
    if isinstance(hybrid, Mapping):
        result["sortHybridTable"] = {
            names.get(key, key) if isinstance(key, str) else key: value
            for key, value in hybrid.items()
        }
    if "anchorFrameFrame" in row:
        result["anchorFrameFrame"] = _retarget(row["anchorFrameFrame"], names)
    _rename_glows(row, result, names)
    return result


def rename(original: Table, names: Mapping[str, str], uids: Mapping[str, str]) -> MutableTable:
    rows = [_rename_row(row, names, uids) for row in records(original)]
    envelope: MutableTable = dict(original)
    envelope["d"] = rows[0]
    if "c" in original:
        envelope["c"] = dict(enumerate(rows[1:], 1))
    return envelope


def _fresh_name(name: str, taken: set[str]) -> str:
    base = name.removesuffix(" (copy)")
    prefix, sep, suffix = name.rpartition(" (copy ")
    if sep and suffix.endswith(")") and digits(suffix[:-1], 3):
        base = prefix
    candidate = base + " (copy)"
    number = 2
    while candidate in taken:
        candidate = f"{base} (copy {number})"
        number += 1
    taken.add(candidate)
    return candidate


def _identity(doc: Document) -> tuple[list[str], list[str]]:
    uids = [display.uid for display in doc.displays]
    if any(uid is None for uid in uids):
        raise AuraError("Every display needs a UID before it can be copied.")
    return [display.name for display in doc.displays], [uid for uid in uids if uid]


def _mentioned(doc: Document) -> set[str]:
    """Every name the export refers to, inside it or not. A fresh name must not capture one."""
    mentioned: set[str] = set()
    for row in records(doc.original):
        frames = [row.get("anchorFrameFrame"), *(glow.get("glow_frame") for glow in _glows(row))]
        mentioned.update(target for frame in frames if (target := _target(frame)) is not None)
        if isinstance(parent := row.get("parent"), str):
            mentioned.add(parent)
        if isinstance(children := row.get("controlledChildren"), Mapping):
            mentioned.update(name for name in children.values() if isinstance(name, str))
        if isinstance(hybrid := row.get("sortHybridTable"), Mapping):
            mentioned.update(name for name in hybrid if isinstance(name, str))
    return mentioned


def reserved_names(doc: Document) -> set[str]:
    return {d.name for d in doc.displays} | _mentioned(doc)


def rename_displays(doc: Document, changes: Mapping[str, str]) -> Document:
    """Rename in one pass, allowing swaps while keeping external frame targets external."""
    names, uids = _identity(doc)
    mapping = {name: changes.get(name, name) for name in names}
    if len(set(mapping.values())) != len(names):
        raise AuraError("Choose a unique ForeverAuras name for each display.")
    if set(mapping.values()) & (_mentioned(doc) - set(names)):
        raise AuraError("An external display already uses that name.")
    if all(old == new for old, new in mapping.items()):
        return doc
    identity = {uid: uid for uid in uids}
    result = inspect(encode(rename(doc.original, mapping, identity)))
    reverse = {new: old for old, new in mapping.items()}
    if not equal(rename(result.original, reverse, identity), doc.original):
        raise AuraError("The rename changed more than names and references.")
    return result


def make_copy(doc: Document) -> Document:
    if next(findings(doc), None):
        raise AuraError("Custom code could refer to the original by name. Copying is blocked.")
    names, uids = _identity(doc)
    taken = set(names) | _mentioned(doc)
    new_names = {name: _fresh_name(name, taken) for name in names}
    taken_uids = set(uids)
    new_uids = {uid: fresh_uid(taken_uids) for uid in uids}
    result = inspect(encode(rename(doc.original, new_names, new_uids)))
    restored = restore(doc, result)
    if restored is None or not equal(restored.original, doc.original):
        raise AuraError("The copy changed more than names and UIDs.")
    return result


def restore(before: Document, after: Document) -> Document | None:
    """Map a copy's names and UIDs back by position. None unless the trees correspond."""
    if len(before.displays) != len(after.displays) or any(
        a.region != b.region for a, b in zip(before.displays, after.displays, strict=True)
    ):
        return None
    try:
        names_before, uids_before = _identity(before)
        names_after, uids_after = _identity(after)
    except AuraError:
        return None
    names = dict(zip(names_after, names_before, strict=True))
    uids = dict(zip(uids_after, uids_before, strict=True))
    if set(names_before) & set(names_after) or set(uids_before) & set(uids_after):
        return None
    restored = inspect(encode(rename(after.original, names, uids)))
    return restored if restored.displays == before.displays else None


def is_copy(before: Document, after: Document) -> bool:
    names = {display.name for display in before.displays}
    uids = {display.uid for display in before.displays}
    return not any(d.name in names or d.uid in uids for d in after.displays)
