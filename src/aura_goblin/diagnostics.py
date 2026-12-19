"""Data-only inspection. Only fixed field names and numeric indices may leave this module."""

import hashlib
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel

from .compatibility import PACK, Recipe
from .conversion import Conversion, assess
from .custom_code import Finding
from .custom_code import findings as code_findings
from .document import Document, inspect
from .editing import as_table, validate_icon
from .groups import is_group, validate_group
from .provenance import provenance
from .recipes import RECIPES
from .serialization import AuraError, Table, equal

MAX_FINDINGS = 64
DISCLAIMER = "Checks cover known fields only. They cannot guarantee safety or in-game behaviour."


class Report(BaseModel):
    pack_id: str = PACK.id
    transmission: int
    highest_schema: int
    displays: int
    editable: bool
    summary: str
    findings: list[Finding]
    truncated: bool
    disclaimer: str = DISCLAIMER
    rebuild: Recipe | None = None
    review_id: str | None = None
    provenance: Literal["foreverauras", "weakauras", "unknown"] = "unknown"
    conversion: Conversion | None = None


def _fresh_recipe(doc: Document) -> Recipe | None:
    """Offer only exact factory defaults plus code-only actions or a custom text field."""
    if (
        len(doc.displays) != 1
        or doc.addon_version not in PACK.accepted
        or set(doc.original) != {"d", "m", "s", "v"}
    ):
        return None
    icon = as_table(doc.original["d"])
    if not isinstance(icon.get("customText", ""), str):
        return None
    actions = icon.get("actions")
    if not isinstance(actions, Mapping) or set(actions) != {"init", "start", "finish"}:
        return None
    for entry in actions.values():
        if (
            not isinstance(entry, Mapping)
            or any(
                not isinstance(v, bool if str(k).startswith("do_") else str)
                for k, v in entry.items()
            )
            or any(
                k
                not in (
                    "custom",
                    "do_custom",
                    "do_custom_load",
                    "do_custom_unload",
                    "customOnLoad",
                    "customOnUnload",
                )
                for k in entry
            )
        ):
            return None

    def projection(row: Table) -> Table:
        return {
            key: value
            for key, value in row.items()
            if key not in ("uid", "id", "customText", "actions")
        }

    for recipe, make in RECIPES.items():
        if equal(projection(icon), projection(as_table(inspect(make()).original["d"]))):
            return recipe
    return None


def diagnose(paste: str) -> Report:
    return diagnose_document(inspect(paste))


def diagnose_document(doc: Document) -> Report:
    findings: list[Finding] = []
    truncated = False
    for finding in code_findings(doc):
        if len(findings) == MAX_FINDINGS:
            truncated = True
            break
        findings.append(finding)
    editable = False
    rebuild = None
    review_id = None
    if findings:
        summary = "Import blocked. Custom logic needs review. No code was run or sent to a model."
        if not truncated:
            rebuild = _fresh_recipe(doc)
        if rebuild:
            review_id = hashlib.sha256((PACK.id + doc.paste).encode()).hexdigest()
    else:
        try:
            if is_group(doc):
                validate_group(doc)
                summary = "Supported group. Select a display to edit it."
            else:
                validate_icon(doc)
                summary = "Supported standalone icon. No known custom-code fields detected."
        except AuraError as exc:
            summary = str(exc)
        else:
            editable = True
    source = provenance(doc)
    conversion = None
    if is_group(doc) and not editable:
        try:
            conversion = assess(doc)
        except AuraError:
            conversion = None
        if conversion and not conversion.blocked:
            summary += " You can choose what to carry into a separate converted copy."
    if source == "foreverauras":
        needed = "" if editable else " Not every display can be imported as is."
        summary = (
            f"Exported by ForeverAuras {doc.addon_version}."
            + (" No conversion needed. " if editable else needed + " ")
            + summary
        )
    return Report(
        provenance=source,
        conversion=conversion,
        transmission=doc.transmission,
        highest_schema=doc.highest_schema,
        displays=len(doc.displays),
        editable=editable,
        summary=summary,
        findings=findings,
        truncated=truncated,
        rebuild=rebuild,
        review_id=review_id,
    )
