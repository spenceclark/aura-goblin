"""Data-only inspection. Redact untrusted labels, code and arbitrary version strings."""

import hashlib
from collections.abc import Mapping
from typing import Literal

from pydantic import BaseModel

from . import cooldowns
from .compatibility import PACK, Recipe
from .conversion import Conversion, assess
from .custom_code import Finding
from .custom_code import findings as code_findings
from .document import Document, UnsupportedFormat, inspect
from .editing import as_table
from .groups import geometry_only, is_group, nodes, validate_group, validate_standalone
from .provenance import numeric_version, provenance, require_editable_format, version_warning
from .recipes import RECIPES
from .serialization import AuraError, Table, equal
from .spells import native_selection

MAX_FINDINGS = 64
DISCLAIMER = "Checks cover known fields only. They cannot guarantee safety or in-game behaviour."


class Report(BaseModel):
    pack_id: str = PACK.id
    addon_version: str | None = None
    transmission: int
    highest_schema: int | None
    displays: int | None
    editable: bool
    summary: str
    findings: list[Finding]
    truncated: bool
    disclaimer: str = DISCLAIMER
    rebuild: Recipe | None = None
    review_id: str | None = None
    provenance: Literal["foreverauras", "weakauras", "unknown"] = "unknown"
    conversion: Conversion | None = None
    client_checks: tuple[str, ...] = ()


def client_checks(doc: Document) -> tuple[str, ...]:
    """One check per client dependency, with no imported names or values in the advice."""
    checks: list[str] = []
    for node in nodes(doc):
        triggers = node.data.get("triggers")
        if not isinstance(triggers, Mapping):
            continue
        for index, entry in triggers.items():
            if type(index) is not int or not isinstance(entry, Mapping):
                continue
            trigger = entry.get("trigger")
            if not isinstance(trigger, Mapping):
                continue
            kind = trigger.get("type")
            if kind == "cdm":
                checks.append(
                    "Check that the entry is displayed in Cooldown Manager for your current spec. Linked spells and overrides depend on the client."
                )
            elif kind == "spell" and trigger.get("event") == cooldowns.EVENT:
                checks.append(
                    "Cast your learned rank in combat. Check when the cooldown appears and clears, since the client can restrict timer data."
                )
            elif kind == "aura2":
                checks.append(
                    "Check the older Aura trigger during combat. The client can hide auras it reads."
                )
            elif (
                kind == "secretAura"
                and trigger.get("unit") == "target"
                and trigger.get("debuffType") == "HARMFUL"
                and (selection := native_selection(trigger))
                and selection.kind == "effect"
            ):
                checks.append(
                    "Apply the selected effect and switch targets. The target must gain a matching lasting debuff for the tracker to find it."
                )
    return tuple(dict.fromkeys(checks))


def _fresh_preset(doc: Document) -> Recipe | None:
    """Offer only exact factory defaults plus code-only actions or a custom text field."""
    if doc.newer_schema or len(doc.displays) != 1 or is_group(doc):
        return None
    try:
        require_editable_format(doc)
    except AuraError:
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
    return inspect_import(paste)[0]


def inspect_import(paste: str) -> tuple[Report, Document | None]:
    try:
        doc = inspect(paste)
    except UnsupportedFormat as exc:
        return Report(
            transmission=exc.transmission,
            addon_version=numeric_version(exc.addon_version),
            highest_schema=None,
            displays=None,
            editable=False,
            summary=f"{exc} Inspection only. Display settings were not checked.",
            findings=[],
            truncated=False,
        ), None
    return diagnose_document(doc), doc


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
            rebuild = _fresh_preset(doc)
        if rebuild:
            review_id = hashlib.sha256((PACK.id + doc.paste).encode()).hexdigest()
    else:
        try:
            if is_group(doc):
                validate_group(doc)
                summary = "Supported group. Select a display to edit it."
            else:
                validate_standalone(doc)
                summary = (
                    "Only compatible size or position fields can be edited on this display."
                    if geometry_only(doc)
                    else "Supported standalone display. No known custom-code fields detected."
                )
        except AuraError as exc:
            summary = str(exc)
        else:
            editable = True
    source = provenance(doc)
    conversion = None
    if (is_group(doc) or source == "weakauras") and not editable and not doc.newer_schema:
        try:
            conversion = assess(doc)
        except AuraError:
            conversion = None
        if conversion and not conversion.blocked:
            if is_group(doc):
                summary += " You can choose what to carry into a separate converted copy."
            else:
                summary = "Review the spell cooldown before rebuilding it as a separate ForeverAuras icon."
    if source == "foreverauras":
        warning = version_warning(doc) if editable else None
        if warning:
            summary = f"{warning} {summary}"
        else:
            needed = " No conversion needed." if editable else ""
            summary = f"Exported by ForeverAuras {doc.addon_version}.{needed} {summary}"
    return Report(
        provenance=source,
        client_checks=client_checks(doc) if editable else (),
        addon_version=numeric_version(doc.addon_version),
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
