"""Scoped edits for group members and standalone displays with partial support."""

from dataclasses import dataclass

from . import regions
from .codec import encode
from .custom_code import findings
from .document import GROUPS, Display, Document, inspect
from .editing import (
    Offset,
    Operation,
    Resize,
    as_table,
    check_icon,
    check_icon_edit,
    compare_icons,
    edit_icon,
    validate_icon,
)
from .provenance import require_editable_format
from .serialization import AuraError, MutableTable, Table, Value, equal

# Regions whose own width and height set the drawn size.
SIZED = {"icon", "aurabar", "texture", "progresstexture"}
_GENERIC = {"resize": ("width", "height"), "set_screen_offset": ("xOffset", "yOffset")}


@dataclass(frozen=True)
class Node:
    """A display in export order. IDs are positional and stable while the tree is unchanged."""

    id: str
    position: int
    display: Display
    data: Table

    @property
    def label(self) -> str:
        """A safe reference that never repeats an imported name."""
        if self.position == 0:
            return "The group" if self.display.region in GROUPS else "The display"
        return f"Display {self.position + 1}"


def is_group(doc: Document) -> bool:
    return doc.displays[0].region in GROUPS


def nodes(doc: Document) -> tuple[Node, ...]:
    rows = [as_table(doc.original["d"])]
    children = as_table(doc.original.get("c", {}))
    rows.extend(as_table(children[i]) for i in range(1, len(children) + 1))
    return tuple(
        Node(f"node_{i + 1}", i, display, row)
        for i, (display, row) in enumerate(zip(doc.displays, rows, strict=True))
    )


def resolve(doc: Document, target: str) -> Node:
    key = "node_1" if target == "root" else target
    for node in nodes(doc):
        if node.id == key:
            return node
    raise AuraError("Unknown display. Choose one from the group list.")


def parent_of(doc: Document, node: Node) -> Node | None:
    if node.display.parent is None:
        return None
    return next(other for other in nodes(doc) if other.display.name == node.display.parent)


def editable_display(node: Node) -> bool:
    if not node.display.uid or node.display.region not in regions.REGIONS:
        return False
    try:
        check_icon(node.data)
    except AuraError:
        return False
    return True


def geometry_only(doc: Document) -> bool:
    """A newer standalone display may expose a subset of the usual controls."""
    return doc.newer_schema and not is_group(doc) and not editable_display(nodes(doc)[0])


def validate_standalone(doc: Document) -> None:
    if not geometry_only(doc):
        validate_icon(doc)
        return
    require_editable_format(doc)
    node = nodes(doc)[0]
    if not node.display.uid or node.display.region not in SIZED | regions.REGIONS:
        raise AuraError("Select a supported standalone display with a UID.")
    if next(findings(doc), None):
        raise AuraError("Custom code needs review. This display is inspection-only.")
    if not geometry_fields(doc, node):
        raise AuraError("No compatible size or position fields. This display is inspection-only.")


def validate_group(doc: Document) -> tuple[Node, ...]:
    if not is_group(doc):
        raise AuraError("Expected a group export.")
    require_editable_format(doc)
    if any(display.uid is None for display in doc.displays):
        raise AuraError("Every display in an editable group needs a UID.")
    if next(findings(doc), None):
        raise AuraError("Custom code in this group needs review. It is inspection-only.")
    tree = nodes(doc)
    if doc.newer_schema and not any(geometry_fields(doc, n) or editable_display(n) for n in tree):
        raise AuraError("No compatible display settings. This group is inspection-only.")
    return tree


def _number(value: Value | None) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def geometry_fields(doc: Document, node: Node) -> set[str]:
    """Check independent pairs before offering or applying a scoped edit."""
    fields: set[str] = set()
    if node.display.region in SIZED and all(
        isinstance(value := node.data.get(key), int | float)
        and not isinstance(value, bool)
        and value > 0
        for key in ("width", "height")
    ):
        fields.add("size")
    parent = parent_of(doc, node)
    if (not parent or parent.display.region != "dynamicgroup") and all(
        _number(node.data.get(key)) for key in ("xOffset", "yOffset")
    ):
        fields.add("position")
    return fields


def _generic(doc: Document, node: Node, operations: tuple[Operation, ...]) -> MutableTable:
    fields = geometry_fields(doc, node)
    row = dict(node.data)
    for op in operations:
        if isinstance(op, Resize):
            if "size" not in fields:
                raise AuraError("Only icons, bars and textures with a fixed size can be resized.")
            row["width"], row["height"] = op.width, op.height
        elif isinstance(op, Offset):
            if "position" not in fields:
                raise AuraError("This display has no editable position.")
            row["xOffset"], row["yOffset"] = op.x, op.y
    return row


def _replace(original: Table, position: int, row: Table) -> MutableTable:
    envelope: MutableTable = dict(original)
    if position == 0:
        envelope["d"] = row
    else:
        children = dict(as_table(original["c"]))
        children[position] = row
        envelope["c"] = children
    return envelope


def apply_scoped(doc: Document, operations: tuple[Operation, ...]) -> Document:
    if is_group(doc):
        validate_group(doc)
    else:
        validate_standalone(doc)
    targets = {resolve(doc, op.target).id for op in operations}
    if len(targets) != 1:
        raise AuraError("Edit one display per turn. Select it in the group list first.")
    if len({op.op for op in operations}) != len(operations):
        raise AuraError("Specify each edit only once per turn.")
    node = resolve(doc, operations[0].target)
    if any(isinstance(op, Offset) for op in operations):
        parent = parent_of(doc, node)
        if parent and parent.display.region == "dynamicgroup":
            raise AuraError("A dynamic group arranges its members. Move the group instead.")
    generic = all(isinstance(op, Resize | Offset) for op in operations)
    if node.display.region in ("aurabar", "text") and editable_display(node):
        generic = False
    if generic:
        row = _generic(doc, node, operations)
    elif not editable_display(node):
        if doc.newer_schema:
            raise AuraError(
                "This layout is unverified. Only compatible size or position edits are available."
            )
        raise AuraError(
            "Glow, visibility, caster and countdown edits need a supported display layout. "
            "This display supports size and position only."
        )
    else:
        row = edit_icon(node.data, operations)
    if equal(row, node.data):
        return doc
    result = inspect(encode(_replace(doc.original, node.position, row)))
    if result.displays != doc.displays:
        raise AuraError("The group structure changed unexpectedly.")
    if is_group(result):
        validate_group(result)
    else:
        validate_standalone(result)
    for before, after in zip(nodes(doc), nodes(result), strict=True):
        if before.position != node.position and not equal(before.data, after.data):
            raise AuraError("A display outside the selected one changed unexpectedly.")
    if any(
        key not in ("c", "d") and not equal(value, result.original[key])
        for key, value in doc.original.items()
    ):
        raise AuraError("The export envelope changed unexpectedly.")
    updated = resolve(result, node.id).data
    if generic:
        allowed = {key for op in operations for key in _GENERIC[op.op]}
        if not equal(
            {k: v for k, v in node.data.items() if k not in allowed},
            {k: v for k, v in updated.items() if k not in allowed},
        ):
            raise AuraError("Unexpected change outside the approved settings.")
    else:
        check_icon_edit(node.data, updated, operations)
    return result


def compare_nodes(before: Document, after: Document) -> tuple[str, ...]:
    """Describe verified differences per display, without imported names or strings."""
    if before.displays != after.displays:
        raise AuraError("Cannot compare different groups.")
    changes: list[str] = []
    for old, new in zip(nodes(before), nodes(after), strict=True):
        changes.extend(node_changes(old, new))
    return tuple(changes)


def node_changes(old: Node, new: Node) -> list[str]:
    """Verified differences of one display, labelled by position."""
    changes: list[str] = []
    if equal(old.data, new.data):
        return changes
    if editable_display(old) and editable_display(new):
        details: list[str] = list(compare_icons(old.data, new.data))
    else:
        details = list[str]()
        for label, a, b in (("Size", "width", "height"), ("Position", "xOffset", "yOffset")):
            if not (
                equal(old.data.get(a, 0), new.data.get(a, 0))
                and equal(old.data.get(b, 0), new.data.get(b, 0))
            ):
                details.append(
                    f"{label} changed from ({old.data.get(a)}, {old.data.get(b)}) "
                    f"to ({new.data.get(a)}, {new.data.get(b)})."
                )
        rest = {"width", "height", "xOffset", "yOffset"}
        if not equal(
            {k: v for k, v in old.data.items() if k not in rest},
            {k: v for k, v in new.data.items() if k not in rest},
        ):
            details.append("Other settings changed.")
    changes.extend(f"{new.label}: {detail}" for detail in details)
    return changes
