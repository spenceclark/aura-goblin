"""Data-only inspection. Only fixed field names and numeric indices may leave this module."""

import hashlib
import re
from collections.abc import Iterator, Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .compatibility import PACK, Recipe
from .document import Document, inspect
from .editing import as_table, validate_icon
from .serialization import AuraError, Table, Value, equal
from .workspace import RECIPES

MAX_FINDINGS = 64
DISCLAIMER = "Checks cover known fields only. They cannot guarantee safety or in-game behaviour."
TRIGGER_FIELDS = {
    "customDuration",
    "customName",
    "customIcon",
    "customTexture",
    "customStacks",
    "customVariables",
    "customTriggerLogic",
}
ACTION_FIELDS = {
    "custom": "do_custom",
    "message_custom": "do_message",
    "customOnLoad": "do_custom_load",
    "customOnUnload": "do_custom_unload",
}
ANIMATIONS = {"translate", "scale", "alpha", "rotate", "color"}
LAYOUT = {"customSort", "customGrow", "customAnchorPerUnit"}
SECTIONS = {
    "actions",
    "triggers",
    "trigger",
    "untrigger",
    "conditions",
    "animation",
    "subRegions",
    "additional_triggers",
}
PATH_FIELDS = SECTIONS | {
    "init",
    "start",
    "finish",
    "main",
    "stack",
    "check",
    "checks",
    "changes",
    "value",
    "trigger",
    "untrigger",
}


class Finding(BaseModel):
    model_config = ConfigDict(frozen=True)
    rule_id: str
    path: str
    status: Literal["configured", "disabled", "stored"]
    message: str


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


def _field(table: Table, key: str, value: Value, section: str) -> tuple[str, str | None] | None:
    """Return the capability and an optional enabling flag. No string content heuristics."""
    if key == "customText":
        return "TEXT", None
    if key in LAYOUT:
        return "LAYOUT", None
    if key == "customAnchor":
        return "ANCHOR", None
    if key in TRIGGER_FIELDS or re.fullmatch(r"customOverlay[0-9]{1,2}", key):
        return "TRIGGER", None
    if section == "actions":
        if key in ACTION_FIELDS:
            return "ACTION", ACTION_FIELDS[key]
        if (
            key in ACTION_FIELDS.values()
            and value is True
            and not any(flag == key and table.get(field) for field, flag in ACTION_FIELDS.items())
        ):
            return "ACTION", key
    if section == "animation":
        for part in ANIMATIONS:
            if key == part + "Func" or (
                key == part + "Type" and value == "custom" and not table.get(part + "Func")
            ):
                return "ANIMATION", "use_" + part
    if section == "conditions":
        if key == "value" and (
            table.get("variable") == "customcheck"
            or table.get("property") == "customcode"
            and isinstance(value, str)
        ):
            return "CONDITION", None
        if (
            key in ("variable", "property")
            and value in ("customcheck", "customcode")
            and not table.get("value")
        ):
            return "CONDITION", None
        if key in ("custom", "customcheck", "customcode", "message_custom"):
            return "CONDITION", None
    if key == "custom" and section == "animation":
        return "ANIMATION", None
    if key == "custom" and section == "subRegions":
        return "TEXT", None
    if (
        key == "custom" and section in ("triggers", "trigger", "untrigger", "additional_triggers")
    ) or (
        key == "type"
        and value == "custom"
        and section in ("triggers", "trigger", "untrigger", "additional_triggers")
        and not table.get("custom")
    ):
        return "TRIGGER", None
    return None


def _walk(table: Table, path: str, section: str = "") -> Iterator[Finding]:
    for key, value in table.items():
        if isinstance(key, str) and value and (not isinstance(value, str) or value.strip()):
            match = _field(table, key, value, section)
            if match:
                category, flag = match
                rule = "LUA." + category
                status: Literal["stored", "configured", "disabled"] = "stored"
                if flag and table.get(flag) is False:
                    status = "disabled"
                elif (
                    (flag and table.get(flag) is True)
                    or (category == "TRIGGER" and table.get("type") == "custom")
                    or category == "CONDITION"
                ):
                    status = "configured"
                yield Finding(
                    rule_id=rule, path=f"{path}.{key}", status=status, message=PACK.guide(rule)
                )
        if isinstance(value, Mapping):
            # Arbitrary map keys may themselves contain private data or instructions.
            suffix = (
                f"[{key}]" if isinstance(key, int) else "." + key if key in PATH_FIELDS else "[?]"
            )
            child = key if isinstance(key, str) and key in SECTIONS and not section else section
            yield from _walk(value, path + suffix, child)


def _findings(doc: Document) -> Iterator[Finding]:
    yield from _walk(as_table(doc.original["d"]), "d")
    rows = as_table(doc.original.get("c", {}))
    for i in range(1, len(rows) + 1):
        yield from _walk(as_table(rows[i]), f"c[{i}]")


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
    for finding in _findings(doc):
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
            validate_icon(doc)
        except AuraError as exc:
            summary = str(exc)
        else:
            editable = True
            summary = "Supported standalone icon. No known custom-code fields detected."
    return Report(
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
