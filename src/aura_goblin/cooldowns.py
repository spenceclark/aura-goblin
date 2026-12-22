"""Native cooldown icons for spells, fixed items and equipped slots.

The spell trigger follows a player's ForeverAuras 1.4.74 export. Its single ID
allows rank resolution and overrides. Item and slot triggers use the pinned
1.4.73 prototypes and still need in-game verification.
"""

from collections.abc import Mapping
from typing import Annotated, Literal, Self

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, ValidationError, model_validator

from . import catalogue, class_load, gamedata, layouts
from .serialization import AuraError, MutableTable, Table, equal
from .spells import check_ids, containing, exact_label, resolve

type Show = Literal["cooldown", "ready", "always"]
type GreyWhen = Literal["on_cooldown", "ready", "never"]
GREY_LABEL: dict[GreyWhen, str] = {
    "on_cooldown": "In colour when ready, grey during cooldown.",
    "ready": "Grey when ready, in colour during cooldown.",
    "never": "In colour both when ready and during cooldown.",
}
SHOW: dict[Show, str] = {
    "cooldown": "showOnCooldown",
    "ready": "showOnReady",
    "always": "showAlways",
}
SHOW_LABEL: dict[Show, str] = {
    "cooldown": "While on cooldown",
    "ready": "When ready",
    "always": "Always shown",
}
EVENT = "Cooldown Progress (Spell)"
ITEM_EVENT = "Cooldown Progress (Item)"
SLOT_EVENT = "Cooldown Progress (Equipment Slot)"
ITEM_LIMITS = "This timer does not confirm stock or usability. Check it in game before relying on it in combat."


class _Spec(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid", frozen=True)


MAX_ITEM_ID = 2_147_483_647
ItemId = Annotated[int, Field(gt=0, le=MAX_ITEM_ID)]


def _supported_slot(value: int) -> int:
    if value not in catalogue.equipment_slots():
        raise ValueError("Choose a supported equipment slot.")
    return value


Slot = Annotated[
    int,
    Field(json_schema_extra={"enum": list(catalogue.equipment_slots())}),
    AfterValidator(_supported_slot),
]


class Item(_Spec):
    """Track a fixed item by ID, including consumables."""

    type: Literal["item"]
    item_id: ItemId


class EquipmentSlot(_Spec):
    """Track whatever the player equips in the selected Forever inventory slot."""

    type: Literal["equipment_slot"]
    slot: Slot


ItemSource = Annotated[Item | EquipmentSlot, Field(discriminator="type")]


class ItemCount(_Spec):
    """Require at least this many of an exact item, excluding banks and charges."""

    type: Literal["item_count"]
    item_id: ItemId
    minimum: int = Field(gt=0, le=2_147_483_647)


class ItemEquipped(_Spec):
    """Require this exact item to be equipped, optionally in one particular slot."""

    type: Literal["item_equipped"]
    item_id: ItemId
    slot: Slot | None = None


Filter = Annotated[ItemCount | ItemEquipped, Field(discriminator="type")]


class Activation(_Spec):
    """Extra requirements for visibility. The primary trigger supplies timer and icon."""

    mode: Literal["all"] = "all"
    filters: tuple[Filter, ...] = Field(min_length=1, max_length=2, strict=False)

    @model_validator(mode="after")
    def _distinct(self) -> Self:
        counted: set[int] = set()
        equipped: set[int] = set()
        for entry in self.filters:
            if isinstance(entry, ItemCount):
                if entry.item_id in counted:
                    raise ValueError("Use one minimum per item.")
                counted.add(entry.item_id)
            elif entry.slot is not None:
                if entry.slot in equipped:
                    raise ValueError("Only one item can occupy a slot.")
                equipped.add(entry.slot)
        if len(set(self.filters)) != len(self.filters):
            raise ValueError("Do not repeat a filter.")
        return self


def _count_trigger(item_id: int) -> Table:
    return {
        "type": "item",
        "event": "Item Count",
        "itemName": item_id,
        "use_itemName": True,
        "use_exact_itemName": True,
    }


def _filter_trigger(entry: Filter) -> Table:
    if isinstance(entry, ItemCount):
        return {
            **_count_trigger(entry.item_id),
            "use_count": True,
            "count": entry.minimum,
            "count_operator": ">=",
        }
    trigger: MutableTable = {
        "type": "item",
        "event": "Item Equipped",
        "itemName": entry.item_id,
        "use_itemName": True,
    }
    if entry.slot is not None:
        trigger.update(use_itemSlot=True, itemSlot=entry.slot)
    return trigger


def count_text(index: int) -> Table:
    return {
        "type": "subtext",
        "text_visible": True,
        "text_text": f"%{index}.stacks",
        "text_font": "Friz Quadrata TT",
        "text_fontSize": 14,
        "text_fontType": "OUTLINE",
        "text_automaticWidth": "Auto",
        "text_color": {1: 1, 2: 1, 3: 1, 4: 1},
        "text_justify": "RIGHT",
        "text_selfPoint": "BOTTOMRIGHT",
        "anchor_point": "BOTTOMRIGHT",
        "text_anchorXOffset": -1,
        "text_anchorYOffset": 1,
    }


def compose(
    primary: Table, activation: Activation | None, count: int | None
) -> tuple[MutableTable, MutableTable]:
    """Resolve indexed text and triggers together, keeping progress on trigger 1."""
    regions: MutableTable = {1: {"type": "subbackground"}}
    if activation is None and count is None:
        return {1: primary, "activeTriggerMode": -10}, regions
    entries: MutableTable = {1: primary, "activeTriggerMode": 1, "disjunctive": "all"}
    filters = activation.filters if activation else ()
    count_index = None
    for index, entry in enumerate(filters, 2):
        entries[index] = {"trigger": _filter_trigger(entry), "untrigger": {}}
        if isinstance(entry, ItemCount) and entry.item_id == count:
            count_index = index
    if count is not None:
        if type(count) is not int or not 0 < count <= MAX_ITEM_ID:
            raise AuraError("Choose an exact item ID to display its inventory count.")
        if count_index is None:
            # An unfiltered count reports stock without adding a positive minimum.
            count_index = 2 + len(filters)
            entries[count_index] = {"trigger": _count_trigger(count), "untrigger": {}}
        regions[2] = count_text(count_index)
    return entries, regions


def quantity_index(regions: Table) -> int:
    """The second non-border element is the optional count, before any timer."""
    seen = 0
    for i in range(1, len(regions) + 1):
        part = regions.get(i)
        if isinstance(part, Mapping) and part.get("type") == "subborder":
            continue
        seen += 1
        if seen == 2:
            return i
    return len(regions) + 1


def inventory_count(icon: Table) -> int | None:
    """Find the item by its actual trigger reference. The template checks all other fields."""
    if icon.get("regionType") != "icon":
        return None
    regions = icon.get("subRegions")
    text = regions.get(quantity_index(regions)) if isinstance(regions, Mapping) else None
    if text is None or (isinstance(text, Mapping) and text.get("text_text") == "%p"):
        return None
    token = text.get("text_text") if isinstance(text, Mapping) else None
    entries = icon.get("triggers")
    for index in (2, 3, 4):
        if token != f"%{index}.stacks" or not isinstance(entries, Mapping):
            continue
        entry = entries.get(index)
        trigger = entry.get("trigger") if isinstance(entry, Mapping) else None
        if isinstance(trigger, Mapping) and trigger.get("event") == "Item Count":
            number = trigger.get("itemName")
            if type(number) is int and 0 < number <= MAX_ITEM_ID:
                return number
    raise AuraError("Unsupported inventory count or trigger reference.")


def activation_of(icon: Table) -> Activation | None:
    """Project filter data. Recognition also matches the entire reconstructed trigger table."""
    entries = icon.get("triggers")
    if not isinstance(entries, Mapping) or 2 not in entries:
        return None
    filters: list[Filter] = []
    try:
        for index in (2, 3):
            if index not in entries:
                break
            entry = entries[index]
            trigger = entry.get("trigger") if isinstance(entry, Mapping) else None
            if not isinstance(trigger, Mapping):
                raise AuraError("Invalid cooldown activation trigger.")
            item = trigger.get("itemName")
            if trigger.get("event") == "Item Count":
                if "count" not in trigger:
                    # Display-only counts are last. The template requires the exact
                    # matching subtext reference and rejects any extra triggers.
                    break
                filters.append(
                    ItemCount.model_validate(
                        {"type": "item_count", "item_id": item, "minimum": trigger.get("count")}
                    )
                )
            elif trigger.get("event") == "Item Equipped":
                filters.append(
                    ItemEquipped.model_validate(
                        {"type": "item_equipped", "item_id": item, "slot": trigger.get("itemSlot")}
                    )
                )
            else:
                raise AuraError("Unsupported cooldown activation trigger.")
        if filters:
            return Activation.model_validate(
                {"mode": entries.get("disjunctive"), "filters": filters}
            )
        return None
    except ValidationError:
        raise AuraError("Unsupported cooldown activation settings.") from None


def describe_activation(activation: Activation) -> str:
    requirements: list[str] = []
    for entry in activation.filters:
        name = item_label(Item(type="item", item_id=entry.item_id))
        if isinstance(entry, ItemCount):
            requirements.append(
                f"the count for {name} is at least {entry.minimum} (excluding banks and charges)"
            )
        else:
            where = f" in {catalogue.slot_label(entry.slot)}" if entry.slot else ""
            requirements.append(f"{name} is equipped{where}")
    return " and ".join(requirements)


def describe_count(item_id: int) -> str:
    name = item_label(Item(type="item", item_id=item_id))
    return f"Show the inventory count for {name}, excluding banks and charges."


def item_label(source: ItemSource, *, include_id: bool = True) -> str:
    if isinstance(source, Item):
        if hit := gamedata.current().items.ids.get(source.item_id):
            return f"{hit.name} (item {source.item_id})" if include_id else hit.name
        return f"Item {source.item_id}"
    return catalogue.slot_label(source.slot)


def _item_trigger(source: ItemSource, show: Show) -> Table:
    """The native timer alone cannot establish stock or item usability."""
    if show == "ready":
        raise AuraError(ITEM_LIMITS)
    if isinstance(source, Item):
        event, key, value = ITEM_EVENT, "itemName", source.item_id
    else:
        event, key, value = SLOT_EVENT, "itemSlot", source.slot
    return {
        "type": "item",
        "event": event,
        "use_" + key: True,
        key: value,
        "use_genericShowOn": True,
        "genericShowOn": SHOW[show],
    }


def retarget_trigger(icon: Table, source: ItemSource, mode: Show) -> Table:
    """Replace only the old timer's source fields, preserving pinned trigger defaults."""
    previous = item_source(icon)
    if previous is None:
        raise AuraError("Choose a fixed item or equipment slot cooldown to retarget.")
    owned = _item_trigger(previous, show(icon))
    extras = {key: value for key, value in _trigger(icon).items() if key not in owned}
    return {**extras, **_item_trigger(source, mode)}


def retarget_count(icon: Table, source: ItemSource) -> int | None:
    """Only an overlay matching the original fixed item follows a new fixed item."""
    previous = item_source(icon)
    count = inventory_count(icon)
    if isinstance(previous, Item) and isinstance(source, Item) and count == previous.item_id:
        return source.item_id
    return count


def item_icon(
    source: ItemSource,
    show: Show = "always",
    activation: Activation | None = None,
    inventory_count: int | None = None,
) -> str:
    return layouts.export_icon(
        _layout(
            item_label(source, include_id=False),
            None,
            _item_trigger(source, show),
            activation,
            inventory_count,
        )
    )


def from_source(
    spell: str | None,
    source: ItemSource | None,
    show: Show,
    activation: Activation | None = None,
    inventory_count: int | None = None,
) -> str:
    if source is not None and spell is None:
        return item_icon(source, show, activation, inventory_count)
    if spell is not None and source is None:
        return cooldown_icon(*resolve(spell), show, activation, inventory_count)
    raise AuraError("Choose exactly one spell, item or equipment slot.")


def cooldown_icon(
    name: str,
    player_class: str | None,
    ids: tuple[int, ...],
    show: Show = "always",
    activation: Activation | None = None,
    inventory_count: int | None = None,
) -> str:
    """A 48 px icon with the game's cooldown swipe and numbers for one spell."""
    return layouts.export_icon(
        _layout(
            name,
            player_class,
            _spell_trigger(min(check_ids(ids)), show),
            activation,
            inventory_count,
        )
    )


def _spell_trigger(spell_id: int, show: Show) -> Table:
    return {
        "type": "spell",
        "event": EVENT,
        "unit": "player",
        "debuffType": "HELPFUL",
        "use_alwaystrue": True,
        "use_spellName": True,
        "spellName": spell_id,
        "use_genericShowOn": True,
        "genericShowOn": SHOW[show],
        "use_track": True,
    }


def _layout(
    name: str,
    player_class: str | None,
    trigger: Table,
    activation: Activation | None,
    count: int | None,
) -> Table:
    entries, regions = compose({"trigger": trigger, "untrigger": {}}, activation, count)
    return {
        **layouts.icon(f"{name} cooldown", player_class),
        "inverse": True,
        "triggers": entries,
        "subRegions": regions,
    }


def _trigger(icon: Table) -> Table:
    triggers = icon.get("triggers")
    entry = triggers.get(1) if isinstance(triggers, Mapping) else None
    trigger = entry.get("trigger") if isinstance(entry, Mapping) else None
    return trigger if isinstance(trigger, Mapping) else {}


def is_cooldown(icon: Table) -> bool:
    trigger = _trigger(icon)
    return (trigger.get("type"), trigger.get("event")) in (
        ("spell", EVENT),
        ("item", ITEM_EVENT),
        ("item", SLOT_EVENT),
    )


def item_source(icon: Table) -> ItemSource | None:
    trigger = _trigger(icon)
    if trigger.get("type") != "item":
        return None
    try:
        if trigger.get("event") == ITEM_EVENT:
            return Item.model_validate({"type": "item", "item_id": trigger.get("itemName")})
        if trigger.get("event") == SLOT_EVENT:
            return EquipmentSlot.model_validate(
                {"type": "equipment_slot", "slot": trigger.get("itemSlot")}
            )
    except ValidationError:
        pass
    raise AuraError("Unsupported cooldown item or equipment slot.")


def identity(icon: Table) -> ItemSource | int:
    return item_source(icon) or spell_id(icon)


def spell_id(icon: Table) -> int:
    value = _trigger(icon).get("spellName")
    if isinstance(value, bool) or not isinstance(value, int):
        raise AuraError("Unsupported cooldown spell.")
    return check_ids((value,))[0]


def show(icon: Table) -> Show:
    saved = _trigger(icon).get("genericShowOn")
    for mode, value in SHOW.items():
        if saved == value:
            return mode
    raise AuraError("Unsupported cooldown visibility.")


def grey_conditions(when: GreyWhen) -> Table:
    """FA tests trigger 1's native On Cooldown boolean with a numeric needle."""
    if when == "never":
        return {}
    return {
        1: {
            "check": {
                "trigger": 1,
                "variable": "onCooldown",
                "value": 1 if when == "on_cooldown" else 0,
            },
            "changes": {1: {"property": "desaturate", "value": True}},
        }
    }


def grey_when(icon: Table) -> GreyWhen:
    conditions = icon.get("conditions", {})
    if isinstance(conditions, Mapping) and conditions:
        # The compact grey shortcut precedes independent styling rules.
        prefix: Table = {1: conditions.get(1, {})}
        if equal(prefix, grey_conditions("on_cooldown")):
            return "on_cooldown"
        if equal(prefix, grey_conditions("ready")):
            return "ready"
    return "never"  # Unknown rules will fail the full template comparison.


def visibility_label(icon: Table) -> str:
    mode = show(icon)
    if activation_of(icon) and mode == "always":
        return "Whenever item filters match"
    return SHOW_LABEL[mode]


def label(icon: Table) -> str:
    if source := item_source(icon):
        return item_label(source)
    number = spell_id(icon)
    known = containing(number)
    return known.label if known else exact_label(number)


def template(icon: Table) -> Table | None:
    """Reconstruct the cooldown layout from the recognised source and visibility."""
    try:
        mode = show(icon)
        activation = activation_of(icon)
        count = inventory_count(icon)
        if source := item_source(icon):
            return _layout(item_label(source), None, _item_trigger(source, mode), activation, count)
        number = spell_id(icon)
    except AuraError:
        return None
    load = icon.get("load")
    if not isinstance(load, Mapping):
        return None
    player_class = class_load.read(load)
    return _layout("spell", player_class, _spell_trigger(number, mode), activation, count)
