"""Build a HUD: add new icons to a group and arrange its icons. One structural change per revision.

Every existing display keeps its data. The only change to an existing display is the
member list of the root when a nested (2000) export gains a member, or the icon's
position when a new draft's icon becomes the first member of a new group.
"""

import secrets

from .codec import ALPHABET, encode
from .compatibility import PACK
from .cooldowns import cooldown_icon
from .document import Document, inspect
from .editing import MAX_MEMBERS as MAX_MEMBERS
from .editing import (
    AddAura,
    Arrange,
    Reorder,
    as_table,
    aura_layout,
    check_icon_edit,
    edit_icon,
    recipe_of,
)
from .groups import SIZED, Node, is_group, node_changes, nodes, validate_group
from .serialization import AuraError, MutableTable, Table, Value, equal
from .spells import resolve as resolve_spell

GAP = 4


def _number(value: Value | None) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    return float(value)


def _whole(value: float) -> int | float:
    return int(value) if value == int(value) else value


def _unique(name: str, taken: set[str]) -> str:
    if name not in taken:
        return name
    for n in range(2, 1000):
        candidate = f"{name} {n}"
        if candidate not in taken:
            return candidate
    raise AuraError("Too many displays with the same name.")


def new_member(op: AddAura) -> MutableTable:
    if op.kind == "cooldown":
        label, player_class, ids = resolve_spell(op.spell)
        paste = cooldown_icon(label, player_class, ids, op.show)
        row = dict(as_table(inspect(paste).original["d"]))
    else:
        row = dict(aura_layout(op.spell, op.unit, op.caster))
        row["uid"] = "".join(secrets.choice(ALPHABET) for _ in range(11))
    if op.settings:
        updated = edit_icon(row, op.settings)
        check_icon_edit(row, updated, op.settings)
        row = updated
    row["xOffset"] = row["yOffset"] = 0
    return row


def _members(doc: Document) -> list[Node]:
    """Direct members of the root, in order."""
    root = doc.displays[0].name
    return [node for node in nodes(doc)[1:] if node.display.parent == root]


def _place(members: list[Node], width: float) -> tuple[float, float]:
    """Right of the rightmost direct member, on its row."""
    best: tuple[float, float] | None = None
    for node in members:
        x, y, w = (_number(node.data.get(k)) for k in ("xOffset", "yOffset", "width"))
        if x is None or y is None or w is None:
            continue
        edge = x + w / 2
        if best is None or edge > best[0]:
            best = (edge, y)
    if best is None:
        return 0, 0
    return best[0] + GAP + width / 2, best[1]


def _group(icon: Table) -> MutableTable:
    """A plain group at the icon's screen position, for a new draft becoming a HUD."""
    return {
        "id": "HUD • AuraGoblin",
        "uid": "".join(secrets.choice(ALPHABET) for _ in range(11)),
        "internalVersion": PACK.schema_version,
        "tocversion": PACK.interface,
        "regionType": "group",
        "anchorFrameType": "SCREEN",
        "anchorPoint": "CENTER",
        "selfPoint": "CENTER",
        "xOffset": icon["xOffset"],
        "yOffset": icon["yOffset"],
        "load": {},
        "triggers": {},
        "conditions": {},
        "actions": {"init": {}, "start": {}, "finish": {}},
        "animation": {phase: {"type": "none"} for phase in ("start", "main", "finish")},
        "information": {},
    }


def add_aura(doc: Document, op: AddAura) -> Document:
    row = new_member(op)
    if not is_group(doc):
        # A new draft's icon becomes the first member of a new group, at the same place.
        recipe_of(as_table(doc.original["d"]))
        first = {**as_table(doc.original["d"]), "xOffset": 0, "yOffset": 0}
        group = _group(as_table(doc.original["d"]))
        row["id"] = _unique(str(row["id"]), {str(first["id"]), str(group["id"])})
        row["xOffset"] = _whole(
            ((_number(first["width"]) or 48) + (_number(row["width"]) or 48)) / 2 + GAP
        )
        envelope: MutableTable = {**doc.original, "d": group, "c": {1: first, 2: row}}
        result = inspect(encode(envelope))
        validate_group(result)
        recipe_of(as_table(as_table(result.original["c"])[2]))
        return result
    validate_group(doc)
    if len(doc.displays) >= MAX_MEMBERS:
        raise AuraError(f"Groups built here hold at most {MAX_MEMBERS} displays.")
    root = dict(as_table(doc.original["d"]))
    row["id"] = _unique(str(row["id"]), {d.name for d in doc.displays})
    if root["regionType"] == "group":
        x, y = _place(_members(doc), _number(row["width"]) or 48)
        row["xOffset"], row["yOffset"] = _whole(x), _whole(y)
    children = dict(as_table(doc.original["c"]))
    nested = doc.transmission == 2000
    if nested:
        row["parent"] = root["id"]
        listed = as_table(root.get("controlledChildren", {}))
        root["controlledChildren"] = {**listed, len(listed) + 1: row["id"]}
    children[len(children) + 1] = row
    result = inspect(encode({**doc.original, "d": root, "c": children}))
    if result.displays[: len(doc.displays)] != doc.displays:
        raise AuraError("The group structure changed unexpectedly.")
    validate_group(result)
    for before, after in zip(nodes(doc), nodes(result), strict=False):
        data = dict(after.data)
        if before.position == 0 and nested:
            data["controlledChildren"] = before.data.get("controlledChildren", {})
        if not equal(before.data, data):
            raise AuraError("An existing display changed unexpectedly.")
    recipe_of(nodes(result)[-1].data)
    return result


ANCHORS = ("anchorFrameType", "anchorPoint", "selfPoint")


def arrange(doc: Document, op: Arrange) -> Document:
    validate_group(doc)
    if as_table(doc.original["d"])["regionType"] != "group":
        raise AuraError("A dynamic group arranges its members itself. Set its spacing in game.")
    members = [
        node
        for node in _members(doc)
        if node.display.region in SIZED
        and all(
            _number(node.data.get(k)) is not None for k in ("xOffset", "yOffset", "width", "height")
        )
    ]
    if len(members) < 2:
        raise AuraError("Arranging needs at least two icons, bars or textures in the group.")
    if len({tuple(str(node.data.get(k)) for k in ANCHORS) for node in members}) != 1:
        raise AuraError(
            "These displays use different anchor points, so a layout by offsets would be uneven."
            " Move them one at a time."
        )
    x0, y0 = (_number(members[0].data[k]) or 0 for k in ("xOffset", "yOffset"))
    columns = len(members) if op.layout == "row" else 1 if op.layout == "column" else op.columns
    width = max(_number(n.data["width"]) or 0 for n in members)
    height = max(_number(n.data["height"]) or 0 for n in members)
    envelope: MutableTable = dict(doc.original)
    children = dict(as_table(doc.original["c"]))
    for index, node in enumerate(members):
        column, line = index % columns, index // columns
        x = x0 + column * (width + op.spacing)
        y = y0 - line * (height + op.spacing)
        moved: MutableTable = dict(node.data)
        moved["xOffset"], moved["yOffset"] = _whole(x), _whole(y)
        children[node.position] = moved
    envelope["c"] = children
    result = inspect(encode(envelope))
    if result.displays != doc.displays:
        raise AuraError("The group structure changed unexpectedly.")
    validate_group(result)
    for before, after in zip(nodes(doc), nodes(result), strict=True):
        rest: set[str] = {"xOffset", "yOffset"} if before in members else set()
        if not equal(
            {k: v for k, v in before.data.items() if k not in rest},
            {k: v for k, v in after.data.items() if k not in rest},
        ):
            raise AuraError("A display outside the arrangement changed unexpectedly.")
    return result


def reorder(doc: Document, op: Reorder) -> Document:
    validate_group(doc)
    members = _members(doc)
    if len(members) != len(doc.displays) - 1:
        # Nested (2000) exports always hold subgroups, so only flat groups reach this point.
        raise AuraError("Reordering works in groups without subgroups.")
    moving = next((node for node in members if node.id == op.target), None)
    if moving is None:
        raise AuraError("Select a display in the group to move it.")
    order = [node for node in members if node is not moving]
    order.insert(min(op.position, len(members)) - 1, moving)
    if order == members:
        raise AuraError(f"{moving.label} is already in that place.")
    # Screen places stay in order, so the moved display takes its new slot's place.
    places = [(node.data.get("xOffset"), node.data.get("yOffset")) for node in members]
    root = dict(as_table(doc.original["d"]))
    children: MutableTable = {}
    for index, node in enumerate(order, start=1):
        row = dict(node.data)
        x, y = places[index - 1]
        if x is not None and y is not None:
            row["xOffset"], row["yOffset"] = x, y
        children[index] = row
    result = inspect(encode({**doc.original, "d": root, "c": children}))
    validate_group(result)
    if sorted(d.name for d in result.displays) != sorted(d.name for d in doc.displays):
        raise AuraError("The group structure changed unexpectedly.")
    old = {node.display.name: node.data for node in members}
    for node in nodes(result)[1:]:
        rest = ("xOffset", "yOffset")
        if not equal(
            {k: v for k, v in old[node.display.name].items() if k not in rest},
            {k: v for k, v in node.data.items() if k not in rest},
        ):
            raise AuraError("A display changed unexpectedly while reordering.")
    return result


def reordered(before: Document, after: Document) -> tuple[str, ...] | None:
    """Describe a group whose members changed order, and any added since, by name."""
    if not is_group(after):
        return None
    new = [d.uid or d.name for d in after.displays[1:]]
    prefix: list[str] = []
    if is_group(before):
        if before.displays[0].uid != after.displays[0].uid:
            return None
        old = [d.uid or d.name for d in before.displays[1:]]
        if not set(old) <= set(new) or [u for u in new if u in old] == old:
            return None
    else:
        # A new draft that became a group, then had its members reordered.
        old = [before.displays[0].uid or before.displays[0].name]
        if old[0] not in new or new[0] == old[0]:
            return None
        prefix = ["Started a new group with the icon."]
    lines = prefix + [
        "Display order: "
        + ", ".join(d.name for d in after.displays[1:])
        + ". Moved displays take the screen place of their new slot."
    ]
    for node in nodes(after)[1:]:
        if (node.display.uid or node.display.name) not in old:
            lines.append(f"Added {node.display.name}: {_describe(node.data)}")
    return tuple(lines)


def added(before: Document, after: Document) -> tuple[str, ...] | None:
    """Describe members added since `before`, or None when it is not an addition."""
    if is_group(before):
        if after.displays[: len(before.displays)] != before.displays or len(after.displays) <= len(
            before.displays
        ):
            return None
        start = len(before.displays)
        prefix: tuple[str, ...] = ()
    else:
        if not is_group(after) or len(after.displays) < 3:
            return None
        first = nodes(after)[1]
        if first.display.uid != before.displays[0].uid:
            return None
        start = 2
        prefix = ("Started a new group with the icon as Display 2.",)
    lines: list[str] = list(prefix)
    if is_group(before):
        for old, new in zip(nodes(before)[1:], nodes(after)[1:start], strict=True):
            lines.extend(node_changes(old, new))
        root, grown = nodes(before)[0], nodes(after)[0]
        listed = {**grown.data, "controlledChildren": root.data.get("controlledChildren", {})}
        if "controlledChildren" not in root.data:
            listed.pop("controlledChildren")
        lines.extend(node_changes(root, Node(grown.id, 0, grown.display, listed)))
    else:
        icon = nodes(before)[0]
        group = nodes(after)[0].data
        if (icon.data["xOffset"], icon.data["yOffset"]) != (group["xOffset"], group["yOffset"]):
            lines.append(f"Group position changed to ({group['xOffset']}, {group['yOffset']}).")
        moved = {**icon.data, "xOffset": 0, "yOffset": 0}
        lines.extend(node_changes(Node("node_2", 1, icon.display, moved), nodes(after)[1]))
    for node in nodes(after)[start:]:
        if node.display.region != "icon":
            return None
        lines.append(f"Added {node.label}: {_describe(node.data)}")
    return tuple(lines)


def _describe(row: Table) -> str:
    from .workspace import summarize  # The summary module depends on this one.

    summary = summarize(row, None)
    return (
        f"{summary.description} Size {summary.width:g} x {summary.height:g} px "
        f"at ({summary.x:g}, {summary.y:g}) in the group."
    )
