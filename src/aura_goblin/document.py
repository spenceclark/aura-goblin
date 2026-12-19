"""Structural inspection of display envelopes for ForeverAuras 1.4.73."""

from collections.abc import Mapping
from dataclasses import dataclass, field

from pydantic import BaseModel, ConfigDict

from .codec import decode
from .compatibility import PACK
from .serialization import MAX_DISPLAYS, AuraError, Table, Value

MAX_SCHEMA = PACK.schema_version
GROUPS = {"group", "dynamicgroup"}


class Display(BaseModel):
    model_config = ConfigDict(strict=True, frozen=True, extra="forbid")

    name: str
    uid: str | None
    region: str
    parent: str | None
    internal_version: int


@dataclass(frozen=True)
class Document:
    paste: str = field(repr=False)
    original: Table = field(repr=False)
    transmission: int
    addon_version: str | None
    displays: tuple[Display, ...]

    @property
    def highest_schema(self) -> int:
        return max(node.internal_version for node in self.displays)


def _table(value: Value | None) -> Table:
    if not isinstance(value, Mapping):
        raise AuraError("Expected a display or group table.")
    return value


def _name(value: Value | None) -> str:
    if not isinstance(value, str) or not value.strip():
        raise AuraError("Expected a non-empty display name, type or identifier.")
    return value


def _array(value: Value | None) -> list[Value]:
    table = _table(value)
    if len(table) >= MAX_DISPLAYS:
        raise AuraError(f"An export may contain at most {MAX_DISPLAYS} displays.")
    if any(i not in table for i in range(1, len(table) + 1)):
        raise AuraError("Group members must be a consecutive list.")
    return [table[i] for i in range(1, len(table) + 1)]


def _display(data: Table, parent: str | None) -> Display:
    schema = data.get("internalVersion", 0)
    if type(schema) is not int or schema < 0:
        raise AuraError("Invalid internal schema version.")
    return Display(
        name=_name(data.get("id")),
        uid=_name(data["uid"]) if "uid" in data else None,
        region=_name(data.get("regionType")),
        parent=parent,
        internal_version=schema,
    )


def _check_nested(nodes: list[Display], records: list[Table]) -> None:
    # Transmission.lua emits a depth-first traversal, including each subgroup
    # immediately before its descendants. Check both directions of each link.
    if not any(node.region in GROUPS for node in nodes[1:]):
        raise AuraError("Expected a subgroup in a 2000 transmission.")
    pending: list[tuple[str, str | None]] = [(nodes[0].name, None)]
    for node, data in zip(nodes, records, strict=True):
        if not pending or pending.pop() != (node.name, node.parent):
            raise AuraError("Invalid group order, parent link or cycle.")
        if node.region in GROUPS:
            children = _array(data.get("controlledChildren"))
            pending.extend((_name(child), node.name) for child in reversed(children))
        elif "controlledChildren" in data:
            raise AuraError("Only groups can have children.")
    if pending:
        raise AuraError("Missing or repeated group member.")


def inspect(paste: str) -> Document:
    original = decode(paste)
    if original.get("m") != "d":
        raise AuraError("Expected a display export.")
    version = original.get("v")
    if type(version) is not int or version not in PACK.transmissions:
        raise AuraError("Unsupported transmission version. Expected 1421 or 2000.")
    root = _table(original.get("d"))
    root_node = _display(root, None)
    if "parent" in root:
        raise AuraError("The root display cannot have a parent.")
    if (root_node.region in GROUPS) != ("c" in original):
        raise AuraError("Only a group export must include a child list.")
    children = [_table(item) for item in _array(original.get("c", {}))]
    records = [root, *children]
    if version == 1421:
        if any("parent" in row or "controlledChildren" in row for row in records):
            raise AuraError("Unexpected explicit links in a flat export.")
        nodes = [root_node, *(_display(row, root_node.name) for row in children)]
        if any(node.region in GROUPS for node in nodes[1:]):
            raise AuraError("Nested groups require a 2000 transmission.")
    else:
        nodes = [root_node, *(_display(row, _name(row.get("parent"))) for row in children)]
        _check_nested(nodes, records)

    uids = [node.uid for node in nodes if node.uid is not None]
    if len(set(uids)) != len(uids) or len({node.name for node in nodes}) != len(nodes):
        raise AuraError("Duplicate display name or UID.")
    document = Document(
        paste=paste,
        original=original,
        transmission=version,
        addon_version=_name(original["s"]) if "s" in original else None,
        displays=tuple(nodes),
    )
    if document.highest_schema > MAX_SCHEMA:
        raise AuraError(
            f"Schema {document.highest_schema} is newer than supported schema {MAX_SCHEMA}."
        )
    return document
