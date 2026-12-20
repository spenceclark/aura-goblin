"""Which addon wrote an export. The !WA:2! prefix alone cannot tell."""

from typing import Literal

from .compatibility import PACK
from .document import Document
from .validation import digits

# ForeverAuras numbers its own schema migrations from 88 (Modernize.lua). WeakAuras
# releases use major versions 2 to 5. Both addons write the same !WA:2! prefix.
FIRST_FA_SCHEMA = 88


def provenance(doc: Document) -> Literal["foreverauras", "weakauras", "unknown"]:
    version = doc.addon_version or ""
    if version in PACK.accepted:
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
