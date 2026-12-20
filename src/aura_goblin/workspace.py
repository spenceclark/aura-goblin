"""Offline turn handling. Only complete, recognised instructions may propose edits."""

from typing import Literal, Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from . import cooldowns
from .codec import encode
from .commands import interpret
from .compatibility import PACK, Recipe
from .cooldowns import cooldown_icon
from .copies import is_copy
from .document import Document
from .editing import (
    DEFAULT_POSITION,
    VISIBILITY,
    AddAura,
    Arrange,
    Offset,
    Proposal,
    TrackCooldown,
    TrackSpell,
    as_table,
    caster_label,
    effects,
    never_load,
    recipe_of,
    text_shown,
    timer_label,
    trigger_of,
    visibility,
)
from .groups import is_group, nodes, recipe_icon, resolve
from .history import History, compare, create_document
from .recipes import RECIPES
from .serialization import AuraError, Table
from .spells import MAX_SPELL_ID, family, spell_icon
from .spells import resolve as resolve_spell
from .validation import NodeId, TurnId

type Mode = Literal["create", "edit"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Start(Input):
    mode: Mode
    recipe: Recipe | None = None
    paste: str | None = Field(default=None, max_length=262144)
    # Only for the any-spell recipe: a catalog key or one exact spell ID.
    spell: str | None = Field(default=None, max_length=200)
    spell_id: int | None = Field(default=None, ge=1, le=MAX_SPELL_ID)
    unit: Literal["player", "target"] = "player"
    caster: Literal["mine", "any"] = "any"
    track: Literal["aura", "cooldown"] = "aura"


class Revision(Input):
    base_revision: int = Field(ge=0)


class Turn(Revision):
    assisted: bool = False
    turn_id: TurnId
    selected_node: NodeId = "root"
    text: str = Field(min_length=1, max_length=1200)


class Decision(Revision):
    proposal_id: str
    accept: bool


class Navigate(Revision):
    direction: Literal["undo", "redo"]


class Summary(BaseModel):
    recipe: Recipe
    # From the recipe or the pinned spell catalog, never from the imported name.
    spell: str
    player_class: str | None
    width: float
    height: float
    x: float
    y: float
    unit: str
    caster: str
    visibility: str
    countdown: str
    red_below: float | None
    glow: float | None
    name: bool | None = None
    label: bool | None = None
    never_load: bool
    addon: str | None
    description: str


class NodeView(BaseModel):
    """Imported names are untrusted display text. Escape them and keep them out of model input."""

    id: str
    name: str
    region: str
    depth: int
    parent: str | None
    width: float | None
    height: float | None
    x: float | None
    y: float | None
    summary: Summary | None


class Message(BaseModel):
    role: Literal["user", "assistant"]
    text: str


class AnswerLabel(BaseModel):
    label: str = Field(min_length=1, max_length=80)


class Answer(AnswerLabel):
    """A server-held choice bound to the revision that was shown."""

    proposal: Proposal


class Pending(BaseModel):
    id: str
    changes: tuple[str, ...]


class View(BaseModel):
    pack_id: str = PACK.id
    model: str | None = None
    remaining: int = 0
    available: bool = False
    id: str
    revision: int
    mode: Mode
    empty: bool
    summary: Summary | None
    selected: str = "root"
    addon: str | None = None
    separate: bool = False
    converted: bool = False
    omitted: list[str] = Field(default_factory=list[str])
    rebuilt: list[str] = Field(default_factory=list[str])
    nodes: list[NodeView] = Field(default_factory=list["NodeView"])
    messages: list[Message]
    answers: list[AnswerLabel] = Field(default_factory=list[AnswerLabel])
    pending: Pending | None
    can_undo: bool
    can_redo: bool
    changes: tuple[str, ...]
    latest: tuple[str, ...]


def blocked_input(text: str) -> bool:
    lower = text.lower()
    if any(marker in lower for marker in ("!wa:", "!fa:", "aura_env", "sk-or-")):
        return True
    if "function(" in "".join(lower.split()):
        return True
    run = 0
    for c in text:
        run = run + 1 if (c.isascii() and c.isalnum()) or c in "()" else 0
        if run >= 90:
            return True
    return False


class Workspace(BaseModel):
    original_paste: str | None = Field(default=None, repr=False)
    # Sessions written before pack IDs used this first compatibility release.
    pack_id: str = "fa-1.4.73-m1-cae22b143b80"
    ai_history: list[Message] = Field(default_factory=list[Message])
    mode: Mode
    # None represents the blank revision before the first creation is accepted.
    versions: list[str | None]
    # Exported offsets alone can't distinguish a short row from a partially filled grid.
    layouts: dict[int, Arrange] = Field(default_factory=dict[int, Arrange])
    cursor: int = 0
    revision: int = 0
    messages: list[Message] = Field(default_factory=list[Message])
    proposal: Proposal | None = None
    pending: Pending | None = None
    latest: tuple[str, ...] = ()
    selected: NodeId = "root"
    # A conversion is always a new copy. Labels only, never imported names.
    omitted: list[str] = Field(default_factory=list[str])
    rebuilt: list[str] = Field(default_factory=list[str])
    converted: bool = False
    # One-click replies to the last question; any new turn replaces them.
    choices: list[Answer] = Field(default_factory=list[Answer])

    @classmethod
    def start(cls, request: Start, *, separate: bool = False) -> Self:
        if request.recipe != "spell" and (
            request.spell is not None or request.spell_id is not None or request.track != "aura"
        ):
            raise AuraError("A spell can only be chosen for the any-spell icon.")
        if (
            request.mode == "create"
            and request.recipe is None
            and request.paste is None
            and not separate
        ):
            return cls(mode="create", versions=[None], pack_id=PACK.id)
        if request.mode == "edit" and request.paste and request.recipe is None:
            paste = request.paste
        elif request.track == "cooldown" and request.mode == "create" and request.paste is None:
            if bool(request.spell) == bool(request.spell_id):
                raise AuraError("Choose a spell or enter one spell ID.")
            label, player_class, ids = resolve_spell(request.spell or f"id/{request.spell_id}")
            paste = cooldown_icon(label, player_class, ids)
        elif request.mode == "create" and request.recipe == "spell" and request.paste is None:
            paste = spell_icon(
                request.spell,
                request.spell_id,
                target=request.unit == "target",
                own_only=request.caster == "mine",
            )
        elif request.mode == "create" and request.recipe in RECIPES and request.paste is None:
            paste = RECIPES[request.recipe]()
        else:
            raise AuraError("Choose a recipe to create, or paste an icon or group to edit.")
        original = History.start(paste).current.original
        if request.mode == "create":
            # Game examples can already have a player-selected position.
            icon = as_table(original["d"])
            original = {
                **original,
                "d": {**icon, "xOffset": DEFAULT_POSITION.x, "yOffset": DEFAULT_POSITION.y},
            }
            paste = encode(original)
        if separate:
            if request.mode != "create" or not request.recipe:
                raise AuraError("Only a new template can be used for a separate copy.")
            icon = as_table(original["d"])
            name = f"AuraGoblin - {PACK.templates[request.recipe].name} copy {icon['uid']}"
            paste = encode({**original, "d": {**icon, "id": name}})
        state = cls(mode=request.mode, versions=[paste], pack_id=PACK.id)
        state.say(state.description())
        return state

    def say(self, text: str) -> None:
        self.messages.append(Message(role="assistant", text=text))
        self.messages = self.messages[-40:]

    @property
    def empty(self) -> bool:
        return self.versions[self.cursor] is None

    @property
    def layout(self) -> Arrange | None:
        return self.layouts.get(self.cursor)

    def _next_layout(self, proposal: Proposal) -> Arrange | None:
        for op in reversed(proposal.operations):
            if isinstance(op, Arrange):
                return op.model_copy(update={"target": "root"})
            if isinstance(op, Offset) and op.target not in ("root", "node_1"):
                # A hand-positioned member must not snap back on the next append.
                return None
        return self.layout

    def current(self) -> History:
        if self.pack_id != PACK.id:
            raise AuraError(
                "This draft needs its original compatibility pack. Its saved revision is unchanged."
            )
        paste = self.versions[self.cursor]
        if paste is None:
            raise AuraError("Create and apply an icon or HUD first.")
        return History.start(paste)

    def separate(self) -> bool:
        """The working revision has fresh identities, so it imports beside the original."""
        original = self.versions[0]
        return original is not None and is_copy(History.start(original).current, self.document())

    def export_paste(self) -> str:
        # Revalidate the working revision, never feed the raw import back into the API codec.
        checked = self.current().current.paste
        if self.cursor == 0 and self.original_paste is not None:
            return self.original_paste.strip()
        return checked.strip()

    def document(self) -> Document:
        return self.current().current

    def summary(self, target: str | None = None) -> Summary:
        """Settings of a recipe icon: the standalone icon or a group member."""
        doc = self.document()
        node = resolve(doc, target or self.selected)
        if not recipe_icon(node):
            raise AuraError("This display supports size and position only.")
        return summarize(node.data, doc.addon_version)

    def description(self) -> str:
        doc = self.document()
        if not is_group(doc):
            return self.summary("root").description
        members = nodes(doc)[1:]
        text = f"This group has {len(members)} displays. Select one to edit it."
        node = resolve(doc, self.selected)
        if node.position:
            text += f" {node.label} is selected."
            if recipe_icon(node):
                text += " " + summarize(node.data, doc.addon_version).description
        return text

    def node_views(self) -> list[NodeView]:
        if self.empty:
            return []
        doc = self.document()
        if not is_group(doc):
            return []
        members = nodes(doc)
        ids = {node.display.name: node.id for node in members}
        depth: dict[str, int] = {}
        views: list[NodeView] = []
        for node in members:
            parent = ids.get(node.display.parent or "")
            depth[node.id] = depth[parent] + 1 if parent else 0

            def number(key: str, row: Table = node.data) -> float | None:
                value = row.get(key)
                if isinstance(value, bool) or not isinstance(value, int | float):
                    return None
                return float(value)

            views.append(
                NodeView(
                    id=node.id,
                    name=node.display.name[:80],
                    region=node.display.region,
                    depth=depth[node.id],
                    parent=parent,
                    width=number("width"),
                    height=number("height"),
                    x=number("xOffset"),
                    y=number("yOffset"),
                    summary=summarize(node.data, doc.addon_version) if recipe_icon(node) else None,
                )
            )
        return views

    def view(self, sid: str) -> View:
        doc = None if self.empty else self.document()
        selected = resolve(doc, self.selected) if doc else None
        original = self.versions[0]
        return View(
            id=sid,
            revision=self.revision,
            mode=self.mode,
            empty=self.empty,
            summary=self.summary() if selected and recipe_icon(selected) else None,
            selected=selected.id if selected else "root",
            addon=doc.addon_version if doc else None,
            separate=self.mode == "edit" and (self.converted or self.separate()),
            converted=self.converted,
            omitted=self.omitted,
            rebuilt=self.rebuilt,
            nodes=self.node_views(),
            messages=self.messages,
            answers=[AnswerLabel(label=c.label) for c in self.choices],
            pending=self.pending,
            can_undo=self.cursor > 0,
            can_redo=self.cursor + 1 < len(self.versions),
            changes=compare(History.start(original).current, doc)
            if original and doc
            else creation_review(doc)
            if doc
            else (),
            latest=self.latest,
        )

    def apply(self, proposal: Proposal) -> str:
        if self.empty:
            if proposal.base_revision != self.revision or self.pack_id != PACK.id:
                raise AuraError("This draft changed. Reload before creating an aura.")
            return create_document(proposal).paste
        if self.mode != "create" and any(
            isinstance(op, TrackSpell | TrackCooldown) for op in proposal.operations
        ):
            raise AuraError("Start a new aura to track another spell. Your import is unchanged.")
        if (
            self.mode != "create"
            and not is_group(self.document())
            and any(isinstance(op, AddAura) for op in proposal.operations)
        ):
            raise AuraError(
                "Import a group to add auras to it, or start a new aura. Your import is unchanged."
            )
        current = History((self.current().current,), revision=self.revision)
        return current.apply(proposal).current.paste

    def validate_turn(self, request: Turn) -> str:
        if self.pending:
            raise AuraError("Apply or discard the pending change first.")
        text = request.text.strip()
        if not text or blocked_input(text):
            raise AuraError("Use Import for an export string. Enter a short instruction here.")
        return text

    def select(self, target: str) -> None:
        if self.empty:
            if target != "root":
                raise AuraError("There are no displays to select yet.")
            return
        self.selected = resolve(self.document(), target).id

    def turn(self, request: Turn) -> None:
        text = self.validate_turn(request)
        self.select(request.selected_node)
        answer = next((a for a in self.choices if a.label == text), None)
        self.choices = []
        self.messages.append(Message(role="user", text=text))
        if answer:
            self.ai_history = (self.ai_history + self.messages[-1:])[-4:]
            self.propose(answer.proposal)
            return
        if self.empty:
            self.say(
                "Use DeepSeek for free chat, or start locally with a recipe or the spell picker."
            )
            return
        if text.lower().rstrip("?") in {
            "what does it do",
            "what does this do",
            "explain",
            "what does this track",
        }:
            self.say(self.description())
            return
        operations = interpret(text, self.selected)
        if not operations:
            self.say(
                "Try ‘grey when missing’, ‘countdown 22’, ‘red below 2s’ or the command guide. Nothing changed."
            )
            return
        if self.layout and all(isinstance(op, AddAura) for op in operations):
            operations = [*operations, self.layout]
        proposal = Proposal(base_revision=request.base_revision, operations=tuple(operations))
        self.propose(proposal)

    def propose(self, proposal: Proposal) -> None:
        result = self.apply(proposal)
        after = History.start(result).current
        changes = creation_review(after) if self.empty else compare(self.document(), after)
        if not changes and (layout := self._next_layout(proposal)) and layout != self.layout:
            # The first row of a grid can occupy exactly the current row's slots.
            columns = f", {layout.columns} columns" if layout.layout == "grid" else ""
            changes = (
                f"Use a {layout.layout}{columns} with {layout.spacing} px spacing for future additions.",
            )
        if not changes:
            self.say("Those settings already match your icon.")
            return
        self.pending = Pending(id=uuid4().hex, changes=changes)
        self.proposal = proposal
        self.say("\n".join(changes))

    def decide(self, request: Decision) -> None:
        if not self.pending or self.pending.id != request.proposal_id or not self.proposal:
            raise AuraError("That proposal is no longer available.")
        if request.accept:
            updated = self.apply(self.proposal)
            layout = self._next_layout(self.proposal)
            self.layouts = {i: value for i, value in self.layouts.items() if i <= self.cursor}
            self.versions = self.versions[: self.cursor + 1] + [updated]
            self.cursor += 1
            if layout:
                self.layouts[self.cursor] = layout
            self.revision += 1
            self.latest = self.pending.changes
            self.say("Applied. You can undo this edit or copy the updated import string.")
        else:
            self.say("Discarded. The draft is unchanged.")
        self.pending = self.proposal = None

    def navigate(self, request: Navigate) -> None:
        if self.pending:
            raise AuraError("Apply or discard the pending change first.")
        index = self.cursor + (-1 if request.direction == "undo" else 1)
        if not 0 <= index < len(self.versions):
            raise AuraError("No revision in that direction.")
        paste = self.versions[index]
        if paste is None:
            self.latest = ("Back to an empty workspace.",)
            self.selected = "root"
        else:
            destination = History.start(paste).current
            self.latest = (
                creation_review(destination)
                if self.empty
                else compare(self.document(), destination, undo=request.direction == "undo")
            )
            if self.selected not in {node.id for node in nodes(destination)}:
                self.selected = "root"
        self.choices = []
        self.cursor = index
        self.revision += 1
        self.say(
            ("Undone. " if request.direction == "undo" else "Restored. ") + " ".join(self.latest)
        )


def creation_review(doc: Document) -> tuple[str, ...]:
    """Describe the actual generated displays before the first commit."""
    root, *children = nodes(doc)
    lines: list[str] = []
    if children:
        lines.append(
            f"HUD with {len(children)} icons at ({root.data['xOffset']}, {root.data['yOffset']})."
        )
    for index, node in enumerate(children or [root], 1):
        icon = summarize(node.data, doc.addon_version)
        prefix = f"{index}. " if children else ""
        lines.append(
            f"{prefix}{icon.description} Size {icon.width:g} × {icon.height:g} px at ({icon.x:g}, {icon.y:g})."
        )
    return tuple(lines)


def spell_label(icon: Table) -> str:
    """Name a spell icon from the pinned catalog, never from the imported display name."""
    stored = as_table(trigger_of(icon)["auraspellids"])
    ids = tuple(int(str(v)) for v in stored.values())
    known = family(ids)
    if known:
        return known.label
    shown = ", ".join(str(i) for i in ids[:3])
    return f"spell {shown}" + (" and more" if len(ids) > 3 else "")


def _summarize_cooldown(icon: Table, addon: str | None) -> Summary:
    label = cooldowns.label(icon)
    load = as_table(icon.get("load"))
    single = as_table(load.get("class")).get("single") if load.get("use_class") else None
    show = cooldowns.show(icon)
    description = f"This icon shows the cooldown of {label} with the game's swipe and numbers. "
    description += {
        "cooldown": "It appears only while the spell is on cooldown.",
        "ready": "It appears only when the spell is ready.",
        "always": "It is always shown.",
    }[show]
    disabled = never_load(icon)
    if disabled:
        description += " Never load is on, so it stays hidden in game until switched off in /fa."

    def numeric(key: str) -> float:
        value = icon[key]
        assert isinstance(value, int | float)
        return float(value)

    return Summary(
        recipe="cooldown",
        spell=label,
        player_class=str(single) if single else None,
        unit="Player",
        caster="Self",
        visibility=cooldowns.SHOW_LABEL[show],
        countdown="Client default",
        red_below=None,
        width=numeric("width"),
        height=numeric("height"),
        x=numeric("xOffset"),
        y=numeric("yOffset"),
        glow=None,
        never_load=disabled,
        addon=addon,
        description=description,
    )


def summarize(icon: Table, addon: str | None) -> Summary:
    recipe = recipe_of(icon)
    if recipe == "cooldown":
        return _summarize_cooldown(icon, addon)
    target = trigger_of(icon)["unit"] == "target"
    spell = {
        "druid": "your own Rejuvenation on yourself",
        "seal": "your active Paladin seal",
        "moonfire": "Moonfire on your target",
        "judgement": "one matching Judgement on your target",
        "spell": "",
    }[recipe]
    label = {
        "druid": "Rejuvenation",
        "seal": "Active seal",
        "moonfire": "Moonfire",
        "judgement": "Judgement",
        "spell": "",
    }[recipe]
    if recipe == "spell":
        label = spell_label(icon)
        spell = label + (" on your target" if target else " on yourself")
    load = as_table(icon.get("load"))
    single = as_table(load.get("class")).get("single") if load.get("use_class") else None
    if target or recipe == "spell":
        spell += " (your casts only)" if caster_label(icon) == "Mine only" else " (any caster)"

    def numeric(key: str) -> float:
        value = icon[key]
        assert isinstance(value, int | float)
        return float(value)

    glow, red = effects(icon)
    mode = visibility(icon)
    timer = timer_label(icon)
    description = f"This icon tracks {spell}. "
    if mode == "missing":
        description += "It appears only when missing. Timers and expiry glow are inactive."
    else:
        description += (
            "It disappears on expiry." if mode == "active" else "It stays grey when missing."
        )
        if glow:
            description += f" It glows below {glow:g} seconds."
        description += f" Countdown: {timer}."
        if red:
            description += f" The countdown turns red below {red:g} seconds."
    disabled = never_load(icon)
    if disabled:
        description += " Never load is on, so it stays hidden in game until switched off in /fa."
    return Summary(
        recipe=recipe,
        spell=label[:1].upper() + label[1:],
        player_class=str(single) if single else None,
        unit="Target" if target else "Player",
        caster=caster_label(icon) if target or recipe in ("druid", "spell") else "Self",
        visibility=VISIBILITY[mode],
        countdown=timer,
        name=text_shown(icon, "name"),
        label=text_shown(icon, "label"),
        red_below=red,
        width=numeric("width"),
        height=numeric("height"),
        x=numeric("xOffset"),
        y=numeric("yOffset"),
        glow=glow,
        never_load=disabled,
        addon=addon,
        description=description,
    )
