"""Scoped edits inside ForeverAuras groups. One display changes per revision."""

from dataclasses import dataclass

from .codec import encode
from .compatibility import PACK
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
)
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
        return "The group" if self.position == 0 else f"Display {self.position + 1}"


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


def recipe_icon(node: Node) -> bool:
    if node.display.region != "icon":
        return False
    try:
        check_icon(node.data)
    except AuraError:
        return False
    return True


def validate_group(doc: Document) -> tuple[Node, ...]:
    if not is_group(doc):
        raise AuraError("Expected a group export.")
    if doc.addon_version not in PACK.accepted or set(doc.original) != {"c", "d", "m", "s", "v"}:
        raise AuraError("Unrecognised export metadata. This group is inspection-only.")
    if any(display.uid is None for display in doc.displays):
        raise AuraError("Every display in an editable group needs a UID.")
    if next(findings(doc), None):
        raise AuraError("Custom code in this group needs review. It is inspection-only.")
    return nodes(doc)


def _number(value: Value | None) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def _generic(doc: Document, node: Node, operations: tuple[Operation, ...]) -> MutableTable:
    row = dict(node.data)
    for op in operations:
        if isinstance(op, Resize):
            if node.display.region not in SIZED or not all(
                _number(row.get(key)) for key in ("width", "height")
            ):
                raise AuraError("Only icons, bars and textures with a fixed size can be resized.")
            row["width"], row["height"] = op.width, op.height
        elif isinstance(op, Offset):
            parent = parent_of(doc, node)
            if parent and parent.display.region == "dynamicgroup":
                raise AuraError("A dynamic group arranges its members. Move the group instead.")
            if not all(_number(row.get(key)) for key in ("xOffset", "yOffset")):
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


def apply_group(doc: Document, operations: tuple[Operation, ...]) -> Document:
    validate_group(doc)
    targets = {resolve(doc, op.target).id for op in operations}
    if len(targets) != 1:
        raise AuraError("Edit one display per turn. Select it in the group list first.")
    if len({op.op for op in operations}) != len(operations):
        raise AuraError("Specify each edit only once per turn.")
    node = resolve(doc, operations[0].target)
    generic = all(isinstance(op, Resize | Offset) for op in operations)
    if generic:
        row = _generic(doc, node, operations)
    elif not recipe_icon(node):
        raise AuraError(
            "Glow, visibility, caster and countdown edits need a known Rejuvenation, Seal, "
            "Moonfire or Judgement icon. This display supports size and position only."
        )
    else:
        row = edit_icon(node.data, operations)
    if equal(row, node.data):
        return doc
    result = inspect(encode(_replace(doc.original, node.position, row)))
    if result.displays != doc.displays:
        raise AuraError("The group structure changed unexpectedly.")
    validate_group(result)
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
    if recipe_icon(old) and recipe_icon(new):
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
