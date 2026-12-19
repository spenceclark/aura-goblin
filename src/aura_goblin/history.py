"""Revision history for standalone icons and groups."""

from dataclasses import dataclass
from typing import Literal

from .document import Document, inspect
from .editing import Proposal, apply_icon, review, validate_icon
from .groups import apply_group, compare_nodes, is_group, validate_group
from .serialization import AuraError


def validate_document(doc: Document) -> None:
    if is_group(doc):
        validate_group(doc)
    else:
        validate_icon(doc)


def apply(doc: Document, proposal: Proposal) -> Document:
    if is_group(doc):
        return apply_group(doc, proposal.operations)
    return apply_icon(doc, proposal.operations)


def compare(before: Document, after: Document) -> tuple[str, ...]:
    if is_group(before):
        return compare_nodes(before, after)
    return review(before, after)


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
