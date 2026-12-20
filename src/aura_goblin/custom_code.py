"""Detect custom-code fields as data. Only fixed field names and numeric indices leave here."""

from collections.abc import Iterator, Mapping
from typing import Literal

from pydantic import BaseModel, ConfigDict

from .compatibility import PACK
from .document import Document
from .serialization import Table, Value
from .validation import digits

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


def _field(table: Table, key: str, value: Value, section: str) -> tuple[str, str | None] | None:
    """Return the capability and an optional enabling flag. No string content heuristics."""
    if key == "customText":
        return "TEXT", None
    if key in LAYOUT:
        return "LAYOUT", None
    if key == "customAnchor":
        return "ANCHOR", None
    if key in TRIGGER_FIELDS or (
        key.startswith("customOverlay") and digits(key.removeprefix("customOverlay"), 2)
    ):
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


def findings(doc: Document) -> Iterator[Finding]:
    yield from _walk(_table(doc.original["d"]), "d")
    rows = _table(doc.original.get("c", {}))
    for i in range(1, len(rows) + 1):
        yield from _walk(_table(rows[i]), f"c[{i}]")


def _table(value: Value | None) -> Table:
    assert isinstance(value, Mapping)
    return value
