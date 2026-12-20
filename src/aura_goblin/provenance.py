"""Identify the exporter separately from the schema it wrote."""

from typing import Literal

from .compatibility import PACK
from .document import Display, Document
from .serialization import AuraError
from .validation import digits

# ForeverAuras numbers its own schema migrations from 88 (Modernize.lua). WeakAuras
# releases use major versions 2 to 5. Both addons write the same !WA:2! prefix.
FIRST_FA_SCHEMA = 88


def numeric_version(version: str | None) -> str | None:
    """Only expose bounded release numbers in diagnostics, never arbitrary pasted text."""
    if not version or len(version) > 27:
        return None
    parts = version.split(".")
    if 2 <= len(parts) <= 4 and all(digits(p, 6) for p in parts):
        return version
    return None


def provenance(doc: Document) -> Literal["foreverauras", "weakauras", "unknown"]:
    version = doc.addon_version or ""
    # The major version distinguishes FA from WA. Check the actual format
    # separately, even when the exporter matches the reference release.
    if version.startswith("1.") and numeric_version(version) is not None:
        return "foreverauras"
    release, sep, suffix = version.partition("-")
    parts = release.split(".")
    valid = (
        2 <= len(parts) <= 4
        and parts[0] in ("2", "3", "4", "5")
        and all(digits(p, 3) for p in parts[1:])
        and (
            not sep
            or (
                1 <= len(suffix) <= 32
                and suffix.isascii()
                and all(c.isalnum() or c in ".-" for c in suffix)
            )
        )
    )
    if valid or doc.highest_schema < FIRST_FA_SCHEMA:
        return "weakauras"
    return "unknown"


def version_warning(doc: Document) -> str | None:
    if doc.newer_schema:
        return (
            f"ForeverAuras {doc.addon_version} uses unverified schema {doc.highest_schema}. "
            "Only compatible settings can be edited. Check the result in game."
        )
    # The pack's "accepted" field records releases with tested exports.
    if provenance(doc) == "foreverauras" and doc.addon_version not in PACK.accepted:
        return f"ForeverAuras {doc.addon_version} is unverified. Check the result in game."
    return None


def envelope_issue(doc: Document) -> str | None:
    """Transmission and graph structure have already been checked by inspect()."""
    if provenance(doc) != "foreverauras":
        return "This export could not be identified as ForeverAuras."
    expected = {"d", "m", "s", "v"}
    if "c" in doc.original:
        expected.add("c")
    if set(doc.original) != expected:
        return "Unrecognised fields in the export envelope."
    return None


def schema_issue(display: Display, label: str = "This display") -> str | None:
    if display.internal_version < PACK.schema_version:
        schema = display.internal_version
        reason = f"uses schema {schema}" if schema else "has no schema version"
        return f"{label} {reason}. Re-export with schema {PACK.schema_version} or later."
    return None


def require_editable_format(doc: Document) -> None:
    if issue := envelope_issue(doc):
        raise AuraError(f"{issue} This export is inspection-only.")
    for index, display in enumerate(doc.displays, 1):
        if issue := schema_issue(display, f"Display {index}"):
            raise AuraError(f"{issue} This export is inspection-only.")
