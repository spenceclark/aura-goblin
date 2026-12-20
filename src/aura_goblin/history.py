"""Revision history for standalone icons and groups."""

from dataclasses import dataclass
from typing import Literal

from .copies import external_anchors, is_copy, make_copy, restore
from .document import Document, inspect
from .editing import (
    AddAura,
    Arrange,
    MakeCopy,
    Proposal,
    apply_icon,
    review,
    same_displays,
    validate_icon,
)
from .groups import apply_group, compare_nodes, is_group, validate_group
from .hud import add_aura, added, arrange
from .serialization import AuraError


def validate_document(doc: Document) -> None:
    if is_group(doc):
        validate_group(doc)
    else:
        validate_icon(doc)


def apply(doc: Document, proposal: Proposal) -> Document:
    structural = [op for op in proposal.operations if isinstance(op, AddAura | Arrange)]
    if structural:
        # New icons in order, then at most one arrangement. A single icon may be edited
        # first (for example to switch the spell of a new draft) before it becomes a group.
        edits = tuple(op for op in proposal.operations if not isinstance(op, AddAura | Arrange))
        layouts = [op for op in structural if isinstance(op, Arrange)]
        if len(layouts) > 1 or (layouts and structural[-1] is not layouts[0]):
            raise AuraError("Arrange once, after adding auras.")
        if edits and (is_group(doc) or any(isinstance(op, MakeCopy) for op in edits)):
            raise AuraError("Edit group members in a separate turn from adding or arranging.")
        if edits:
            doc = apply_icon(doc, edits)
        for op in structural:
            doc = add_aura(doc, op) if isinstance(op, AddAura) else arrange(doc, op)
        return doc
    if any(isinstance(op, MakeCopy) for op in proposal.operations):
        if len(proposal.operations) != 1:
            raise AuraError("Make the copy first, then edit it in the next turn.")
        validate_document(doc)
        result = make_copy(doc)
        validate_document(result)
        return result
    if is_group(doc):
        return apply_group(doc, proposal.operations)
    return apply_icon(doc, proposal.operations)


def compare(before: Document, after: Document, *, undo: bool = False) -> tuple[str, ...]:
    """Differences in verified settings. A copy is compared by display position.

    With undo, `after` is the earlier revision, so a copy is being taken back.
    """
    prefix: tuple[str, ...] = ()
    if not undo and (grown := added(before, after)) is not None:
        return grown
    if undo and added(after, before) is not None:
        return ("Took back the added display.",)
    if not same_displays(before, after):
        restored = restore(before, after) if is_copy(before, after) else None
        if restored is None:
            raise AuraError("Cannot compare different auras.")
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
    if is_group(before):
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
