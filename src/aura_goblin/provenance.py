"""Which addon wrote an export. The !WA:2! prefix alone cannot tell."""

import re
from typing import Literal

from .compatibility import PACK
from .document import Document

# ForeverAuras numbers its own schema migrations from 88 (Modernize.lua). WeakAuras
# releases use major versions 2 to 5. Both addons write the same !WA:2! prefix.
FIRST_FA_SCHEMA = 88


def provenance(doc: Document) -> Literal["foreverauras", "weakauras", "unknown"]:
    version = doc.addon_version or ""
    if version in PACK.accepted:
        return "foreverauras"
    if re.fullmatch(
        r"[2-5]\.[0-9]{1,3}(?:\.[0-9]{1,3}){0,2}(?:-[0-9A-Za-z.-]{1,32})?", version
    ) or (doc.highest_schema < FIRST_FA_SCHEMA):
        return "weakauras"
    return "unknown"
