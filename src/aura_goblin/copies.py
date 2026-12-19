"""Separate copies: fresh names and UIDs with every supported internal reference rewritten.

ForeverAuras 1.4.73 refers to other displays by name in `parent`, `controlledChildren`,
the keys of a dynamic group's `sortHybridTable` and an `anchorFrameFrame` of the form
"WeakAuras:<name>" or "ForeverAuras:<name>" (ForeverAuras.lua, AuraFrameTarget and
Rename). Saved displays never store another display's UID.
"""

import re
import secrets
from collections.abc import Iterator, Mapping

from .codec import ALPHABET, encode
from .custom_code import findings
from .document import Document, inspect
from .editing import as_table
from .serialization import AuraError, MutableTable, Table, equal

PREFIXES = ("WeakAuras:", "ForeverAuras:")
_SUFFIX = re.compile(r" \(copy(?: [0-9]{1,3})?\)$")


def records(original: Table) -> Iterator[Table]:
    yield as_table(original["d"])
    children = as_table(original.get("c", {}))
    for i in range(1, len(children) + 1):
        yield as_table(children[i])


def anchor_target(row: Table) -> str | None:
    frame = row.get("anchorFrameFrame")
    if row.get("anchorFrameType") != "SELECTFRAME" or not isinstance(frame, str):
        return None
    for prefix in PREFIXES:
        if frame.startswith(prefix):
            return frame[len(prefix) :]
    return None


def external_anchors(doc: Document) -> int:
    """Displays anchored to a display that is not part of this export."""
    names = {display.name for display in doc.displays}
    return sum(
        1
        for row in records(doc.original)
        if (target := anchor_target(row)) is not None and target not in names
    )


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
    target = anchor_target(row)
    frame = row.get("anchorFrameFrame")
    if target is not None and target in names and isinstance(frame, str):
        prefix = next(p for p in PREFIXES if frame.startswith(p))
        result["anchorFrameFrame"] = prefix + names[target]
    return result


def rename(original: Table, names: Mapping[str, str], uids: Mapping[str, str]) -> MutableTable:
    rows = [_rename_row(row, names, uids) for row in records(original)]
    envelope: MutableTable = dict(original)
    envelope["d"] = rows[0]
    if "c" in original:
        envelope["c"] = dict(enumerate(rows[1:], 1))
    return envelope


def _fresh_name(name: str, taken: set[str]) -> str:
    base = _SUFFIX.sub("", name)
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


def make_copy(doc: Document) -> Document:
    if next(findings(doc), None):
        raise AuraError("Custom code could refer to the original by name. Copying is blocked.")
    names, uids = _identity(doc)
    taken = set(names)
    new_names = {name: _fresh_name(name, taken) for name in names}
    new_uids: dict[str, str] = {}
    for uid in uids:
        fresh = uid
        while fresh in uids or fresh in new_uids.values():
            fresh = "".join(secrets.choice(ALPHABET) for _ in range(11))
        new_uids[uid] = fresh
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
