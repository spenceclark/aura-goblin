"""Revision history for standalone displays and groups."""

from dataclasses import dataclass
from typing import Literal

from .codec import encode
from .compatibility import PACK
from .copies import external_anchors, is_copy, make_copy, rename_displays, restore
from .document import GROUPS, Document, inspect
from .editing import (
    DEFAULT_POSITION,
    AddAura,
    Arrange,
    MakeCopy,
    Operation,
    Proposal,
    Rename,
    Reorder,
    SetAuraSource,
    SetItemSource,
    TrackCooldown,
    TrackResource,
    TrackSpell,
    apply_icon,
    review,
    same_displays,
    validate_icon,
)
from .groups import (
    apply_scoped,
    compare_nodes,
    geometry_only,
    is_group,
    nodes,
    resolve,
    validate_group,
    validate_standalone,
)
from .hud import add_aura, added, arrange, new_member, reorder, reordered
from .serialization import AuraError


def validate_document(doc: Document) -> None:
    if is_group(doc):
        validate_group(doc)
    else:
        validate_standalone(doc)


def create_document(proposal: Proposal) -> Document:
    """Build the first requested display directly, then apply settings and any siblings."""
    if proposal.member_targets or any(isinstance(op, SetItemSource) for op in proposal.operations):
        raise AuraError("Select an existing item or slot timer before changing its source.")
    if any(isinstance(op, SetAuraSource) for op in proposal.operations):
        raise AuraError("Select an existing aura before changing its source.")
    first, *rest = proposal.operations
    if isinstance(first, TrackResource):
        member = AddAura(
            op="add_aura", kind="resource", resource=first.resource, display=first.display
        )
    elif isinstance(first, TrackSpell):
        member = AddAura(
            op="add_aura",
            spell=first.spell,
            spells=first.spells,
            match_by_duration=first.match_by_duration,
            effect=first.effect,
            aura_type=first.aura_type,
            unit=first.unit,
            caster=first.caster,
            display=first.display,
        )
    elif isinstance(first, TrackCooldown):
        member = AddAura(
            op="add_aura",
            spell=first.spell,
            source=first.source,
            kind="cooldown",
            show=first.show,
            activation=first.activation,
            inventory_count=first.inventory_count,
            display=first.display,
        )
    else:
        raise AuraError("Describe an icon or HUD to create first.")
    icon = new_member(member.model_copy(update={"display_name": first.display_name}))
    icon["xOffset"], icon["yOffset"] = DEFAULT_POSITION.x, DEFAULT_POSITION.y
    doc = inspect(encode({"m": "d", "v": 1421, "s": PACK.addon, "d": icon}))
    validate_icon(doc)
    if not rest:
        return doc
    return apply(doc, Proposal(base_revision=proposal.base_revision, operations=tuple(rest)))


def apply(doc: Document, proposal: Proposal) -> Document:
    if doc.newer_schema and any(
        isinstance(
            op,
            AddAura
            | Arrange
            | Reorder
            | MakeCopy
            | TrackSpell
            | TrackCooldown
            | TrackResource
            | SetAuraSource
            | Rename,
        )
        for op in proposal.operations
    ):
        raise AuraError(
            "This schema supports edits to existing displays only. "
            "Structure and identities must stay unchanged."
        )
    renames = [op for op in proposal.operations if isinstance(op, Rename)]
    if renames:
        validate_document(doc)
        changes = {resolve(doc, op.target).display.name: op.display_name for op in renames}
        if len(changes) != len(renames):
            raise AuraError("Choose one name per display.")
        doc = rename_displays(doc, changes)
        validate_document(doc)
        remaining = tuple(op for op in proposal.operations if not isinstance(op, Rename))
        if not remaining:
            return doc
        targets = tuple(
            t for t in proposal.member_targets if any(op.target == t for op in remaining)
        )
        proposal = Proposal(
            base_revision=proposal.base_revision, operations=remaining, member_targets=targets
        )
    if proposal.member_targets:
        return _revise(doc, proposal)
    structural = [op for op in proposal.operations if isinstance(op, AddAura | Arrange | Reorder)]
    if structural:
        # New icons in order, then at most one arrangement. A single icon may be edited
        # first (for example to switch the spell of a new draft) before it becomes a group.
        edits = tuple(
            op for op in proposal.operations if not isinstance(op, AddAura | Arrange | Reorder)
        )
        layouts = [op for op in structural if isinstance(op, Arrange)]
        if is_group(doc):
            root = doc.displays[0].name
            for op in structural:
                if isinstance(op, Reorder):
                    continue  # Its target is the member it moves, checked when it runs.
                node = resolve(doc, op.target)
                if node.position and (node.display.parent != root or node.display.region in GROUPS):
                    raise AuraError(
                        "Adding and arranging work on the top-level group. Select the group or"
                        " one of its direct members."
                    )
        if len(layouts) > 1 or (layouts and structural[-1] is not layouts[0]):
            raise AuraError("Arrange once, after adding auras.")
        if edits and (is_group(doc) or any(isinstance(op, MakeCopy) for op in edits)):
            raise AuraError("Edit group members in a separate turn from adding or arranging.")
        if edits:
            doc = apply_icon(doc, edits)
        for op in structural:
            if isinstance(op, AddAura):
                doc = add_aura(doc, op)
            elif isinstance(op, Reorder):
                doc = reorder(doc, op)
            else:
                doc = arrange(doc, op)
        return doc
    if any(isinstance(op, MakeCopy) for op in proposal.operations):
        if len(proposal.operations) != 1:
            raise AuraError("Make the copy first, then edit it in the next turn.")
        validate_document(doc)
        result = make_copy(doc)
        validate_document(result)
        return result
    if is_group(doc) or geometry_only(doc):
        return apply_scoped(doc, proposal.operations)
    return apply_icon(doc, proposal.operations)


def _revise(doc: Document, proposal: Proposal) -> Document:
    """Check member edits against stable IDs before any additions. Publish only the final copy."""
    if not is_group(doc):
        raise AuraError("Select a group to revise its members.")
    edits: dict[str, list[Operation]] = {}
    additions: list[Operation] = []
    for op in proposal.operations:
        if isinstance(op, AddAura | Arrange):
            additions.append(op)
        elif additions or isinstance(
            op, TrackSpell | TrackCooldown | TrackResource | Reorder | MakeCopy
        ):
            raise AuraError("Revise existing members first, then append and arrange.")
        else:
            member = resolve(doc, op.target)
            if not member.position:
                raise AuraError("Choose a member of the group.")
            edits.setdefault(member.id, []).append(op)
    if tuple(edits) != proposal.member_targets:
        raise AuraError("The selected members changed. Review the group again.")
    for changes in edits.values():
        doc = apply_scoped(doc, tuple(changes))
    if additions:
        doc = apply(
            doc, Proposal(base_revision=proposal.base_revision, operations=tuple(additions))
        )
    return doc


def compare(before: Document, after: Document, *, undo: bool = False) -> tuple[str, ...]:
    """Differences in verified settings. A copy is compared by display position.

    With undo, `after` is the earlier revision, so a copy is being taken back.
    """
    # Align names by UID before checking structure and settings. Use the larger tree's
    # names so a newly added member can reuse a name freed in this same revision.
    smaller, larger = (after, before) if undo else (before, after)
    by_uid = {d.uid: d.name for d in larger.displays if d.uid}
    changes = {
        d.name: by_uid[d.uid]
        for d in smaller.displays
        if d.uid in by_uid and d.name != by_uid[d.uid]
    }
    if changes:
        aligned = rename_displays(smaller, changes)
        renamed = tuple(f"{n.label} renamed." for n in nodes(smaller) if n.display.name in changes)
        settings = compare(before, aligned, undo=True) if undo else compare(aligned, after)
        return settings + renamed
    prefix: tuple[str, ...] = ()
    if not undo and (grown := added(before, after)) is not None:
        return grown
    if undo and (restored_members := added(after, before, undo=True)) is not None:
        return restored_members
    if (moved := reordered(before, after)) is not None:
        return moved
    if not same_displays(before, after):
        restored = restore(before, after) if is_copy(before, after) else None
        if restored is None:
            summary = _copied_and_grown(before, after)
            if summary is None:
                raise AuraError("Cannot compare different auras.")
            return summary
        count = len(after.displays)
        displays = "display." if count == 1 else "displays."
        if undo:
            prefix = (f"Previous names and UIDs back for {count} {displays}",)
        else:
            prefix = (
                f"Separate copy: new names and UIDs for {count} {displays}"
                " Importing it keeps the original unchanged.",
            )
        if not undo and external_anchors(after):
            prefix += (
                "Some displays stay anchored to displays outside this export. Check them in game.",
            )
        after = restored
    if is_group(before) or geometry_only(before):
        return prefix + compare_nodes(before, after)
    return prefix + review(before, after)


@dataclass(frozen=True)
class History:
    """Immutable single-session history. Revision numbers never rewind on undo."""

    documents: tuple[Document, ...]
    cursor: int = 0
    revision: int = 0

    @classmethod
    def start(cls, paste: str) -> History:
        doc = inspect(paste)
        validate_document(doc)
        return cls((doc,))

    @property
    def current(self) -> Document:
        return self.documents[self.cursor]

    def _check(self, base_revision: int) -> None:
        if base_revision != self.revision:
            raise AuraError("Stale revision. Reload the current icon.")

    def apply(self, proposal: Proposal) -> History:
        self._check(proposal.base_revision)
        updated = apply(self.current, proposal)
        if updated is self.current:
            return self
        return History(
            (*self.documents[: self.cursor + 1], updated), self.cursor + 1, self.revision + 1
        )

    def navigate(self, direction: Literal["undo", "redo"], base_revision: int) -> History:
        self._check(base_revision)
        if direction not in ("undo", "redo"):
            raise AuraError("Choose undo or redo.")
        cursor = self.cursor + (-1 if direction == "undo" else 1)
        if not 0 <= cursor < len(self.documents):
            raise AuraError("No revision in that direction.")
        return History(self.documents, cursor, self.revision + 1)


def _copied_and_grown(before: Document, after: Document) -> tuple[str, ...] | None:
    """A separate copy that also gained or reordered displays, summarised by count."""
    if len(after.displays) < len(before.displays) or not is_group(after):
        return None
    old = {d.uid for d in before.displays}
    if None in old or old & {d.uid for d in after.displays}:
        return None
    count = len(after.displays) - len(before.displays) - (0 if is_group(before) else 1)
    copied = (
        "Separate copy: new names and UIDs for every display. Importing it keeps the original"
        " unchanged.",
    )
    if count <= 0:
        return (*copied, "Display order: " + ", ".join(d.name for d in after.displays[1:]) + ".")
    return (
        *copied,
        f"{count} added display{'s' if count != 1 else ''}; select one to see its settings.",
    )
