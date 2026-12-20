"""Offline turn handling. Only complete, recognised instructions may propose edits."""

import re
from typing import Literal, Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from . import cooldowns
from .codec import encode
from .compatibility import PACK, Recipe
from .cooldowns import cooldown_icon
from .copies import is_copy
from .document import Document
from .editing import (
    NODE,
    VISIBILITY,
    AddAura,
    Arrange,
    Caster,
    CooldownShow,
    Countdown,
    Glow,
    MakeCopy,
    Offset,
    Operation,
    Proposal,
    Reorder,
    Resize,
    Texts,
    TrackCooldown,
    TrackSpell,
    Visibility,
    WarningColor,
    as_table,
    caster_label,
    effects,
    never_load,
    recipe_of,
    timer_label,
    trigger_of,
    visibility,
)
from .groups import is_group, nodes, recipe_icon, resolve
from .history import History, compare
from .recipes import RECIPES
from .serialization import AuraError, Table
from .spells import MAX_SPELL_ID, family, spell_icon
from .spells import resolve as resolve_spell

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
    turn_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    selected_node: str = Field(default="root", pattern=NODE)
    text: str = Field(min_length=1, max_length=300)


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


class Answer(BaseModel):
    """A one-click reply to a question, and the local command it runs."""

    label: str = Field(max_length=80)
    command: str = Field(max_length=200)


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
    summary: Summary | None
    selected: str = "root"
    addon: str | None = None
    separate: bool = False
    converted: bool = False
    omitted: list[str] = Field(default_factory=list[str])
    rebuilt: list[str] = Field(default_factory=list[str])
    nodes: list[NodeView] = Field(default_factory=list["NodeView"])
    messages: list[Message]
    answers: list[Answer] = Field(default_factory=list[Answer])
    pending: Pending | None
    can_undo: bool
    can_redo: bool
    changes: tuple[str, ...]
    latest: tuple[str, ...]


ADD = re.compile(
    r"(?P<verb>add|track) (?P<key>[a-z]+/[^/]+(?:/[^/]+)?|id/\d{1,10}) as "
    r"(?:(?P<unit>buff|debuff) from (?P<caster>mine|any)|cooldown (?P<show>cooldown|ready|always))"
)


def interpret(text: str, target: str = "root") -> list[Operation]:
    # The spell picker's "add to this aura" form. Keys keep their case.
    if match := ADD.fullmatch(text.strip()):
        cooldown = match["show"] is not None
        if match["verb"] == "track" and cooldown:
            return [TrackCooldown(op="track_cooldown", spell=match["key"], show=match["show"])]  # type: ignore[arg-type]
        if match["verb"] == "track":
            return [
                TrackSpell(
                    op="track_spell",
                    spell=match["key"],
                    unit="target" if match["unit"] == "debuff" else "player",
                    caster="mine" if match["caster"] == "mine" else "any",
                )
            ]
        return [
            AddAura(
                op="add_aura",
                spell=match["key"],
                kind="cooldown" if cooldown else "aura",
                unit="target" if match["unit"] == "debuff" else "player",
                caster="mine" if match["caster"] == "mine" else "any",
                show=match["show"] or "always",  # type: ignore[arg-type]
            )
        ]
    operations: list[Operation] = []
    for phrase in re.split(r"\s*(?:,|\band\b)\s*", text.lower().strip().rstrip(".")):
        if match := re.fullmatch(
            r"(?:resize|size|make it)(?: to)? (\d{1,4})(?:\s*[x×]\s*(\d{1,4}))?(?: ?px)?", phrase
        ):
            operations.append(
                Resize(
                    op="resize",
                    target=target,
                    width=int(match[1]),
                    height=int(match[2] or match[1]),
                )
            )
        elif match := re.fullmatch(
            r"(?:glow|set glow)(?: below| at| to)? (\d{1,4})(?: ?s| seconds?)?", phrase
        ):
            operations.append(
                Glow(op="set_expiry_glow", target=target, below_seconds=int(match[1]))
            )
        elif match := re.fullmatch(r"(?:move|offset)(?: to)? (-?\d{1,5}) (-?\d{1,5})", phrase):
            operations.append(
                Offset(op="set_screen_offset", target=target, x=int(match[1]), y=int(match[2]))
            )
        elif match := re.fullmatch(
            r"(?:move|put)(?: it)? (\d{1,5}) (below|above) cent(?:er|re)", phrase
        ):
            operations.append(
                Offset(
                    op="set_screen_offset",
                    target=target,
                    x=0,
                    y=int(match[1]) * (-1 if match[2] == "below" else 1),
                )
            )
        elif phrase in (
            "active only",
            "while active",
            "missing only",
            "only when missing",
            "grey when missing",
            "gray when missing",
            "always",
        ):
            operations.append(
                Visibility(
                    op="set_visibility",
                    target=target,
                    mode="active"
                    if "active" in phrase
                    else "missing"
                    if "only" in phrase
                    else "always",
                )
            )
        elif phrase in ("while on cooldown", "on cooldown", "when ready", "always shown"):
            operations.append(
                CooldownShow(
                    op="set_cooldown_show",
                    target=target,
                    show="cooldown"
                    if "cooldown" in phrase
                    else "ready"
                    if "ready" in phrase
                    else "always",
                )
            )
        elif match := re.fullmatch(
            r"(?:arrange|line up)(?: (?:them|it|icons))?(?: (?:in|as))?(?: an?)? (row|column|grid)"
            r"(?: (?:with |of )?(\d{1,3})(?: ?px)?(?: spacing| gap| apart)?)?",
            phrase,
        ):
            operations.append(
                Arrange(
                    op="arrange",
                    target=target,
                    layout=match[1],  # type: ignore[arg-type]
                    spacing=int(match[2]) if match[2] else 4,
                )
            )
        elif match := re.fullmatch(
            r"move (?:it|this(?: one)?|this icon|the icon)? ?to (?:the )?"
            r"(start|front|first|beginning|end|back|last|position (\d{1,2}))(?: of the group)?",
            phrase,
        ):
            place = match[1]
            operations.append(
                Reorder(
                    op="reorder",
                    target=target,
                    position=int(match[2])
                    if match[2]
                    else 1
                    if place in ("start", "front", "first", "beginning")
                    else 24,
                )
            )
        elif match := re.fullmatch(
            r"(hide|remove|show|turn off|turn on|add back) (?:the )?"
            r"(spell name|name|text labels?|labels?|texts?|words?)(?: texts?| labels?)?"
            r"(?: (?:from|on) .{1,60})?",
            phrase,
        ):
            show = match[1] in ("show", "turn on", "add back")
            kind = match[2]
            operations.append(
                Texts(
                    op="set_texts",
                    target=target,
                    name=show
                    if kind in ("spell name", "name", "text", "texts", "word", "words")
                    else None,
                    label=show if kind not in ("spell name", "name") else None,
                )
            )
        elif phrase in ("make a copy", "copy", "separate copy", "make a separate copy"):
            operations.append(MakeCopy(op="make_copy", target=target))
        elif phrase in ("mine only", "any caster"):
            operations.append(
                Caster(
                    op="set_caster",
                    target=target,
                    caster="mine" if phrase == "mine only" else "any",
                )
            )
        elif match := re.fullmatch(r"(?:timer|countdown) (off|on|\d{1,3})(?: ?px)?", phrase):
            operations.append(
                Countdown(
                    op="set_countdown",
                    target=target,
                    visible=match[1] != "off",
                    size=int(match[1]) if match[1].isdigit() else None,
                )
            )
        elif match := re.fullmatch(r"red (?:below )?(off|\d{1,4})(?: ?s| seconds?)?", phrase):
            operations.append(
                WarningColor(
                    op="set_red_countdown",
                    target=target,
                    below_seconds=0 if match[1] == "off" else int(match[1]),
                )
            )
        else:
            return []
    return operations


class Workspace(BaseModel):
    original_paste: str | None = Field(default=None, repr=False)
    # Sessions written before pack IDs used this first compatibility release.
    pack_id: str = "fa-1.4.73-m1-cae22b143b80"
    ai_history: list[Message] = Field(default_factory=list[Message])
    mode: Mode
    versions: list[str]
    cursor: int = 0
    revision: int = 0
    messages: list[Message] = Field(default_factory=list[Message])
    proposal: Proposal | None = None
    pending: Pending | None = None
    latest: tuple[str, ...] = ()
    selected: str = Field(default="root", pattern=NODE)
    # A conversion is always a new copy. Labels only, never imported names.
    omitted: list[str] = Field(default_factory=list[str])
    rebuilt: list[str] = Field(default_factory=list[str])
    converted: bool = False
    # One-click replies to the last question; any new turn replaces them.
    answers: list[Answer] = Field(default_factory=list[Answer])

    @classmethod
    def start(cls, request: Start, *, separate: bool = False) -> Self:
        if request.recipe != "spell" and (
            request.spell or request.spell_id or request.track != "aura"
        ):
            raise AuraError("A spell can only be chosen for the any-spell icon.")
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
        elif request.mode == "create" and request.recipe and request.paste is None:
            paste = RECIPES[request.recipe]()
        else:
            raise AuraError("Choose a recipe to create, or paste an icon or group to edit.")
        original = History.start(paste).current.original
        if request.mode == "create":
            # Game examples can already have a player-selected position.
            icon = as_table(original["d"])
            original = {**original, "d": {**icon, "xOffset": 0, "yOffset": -120}}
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

    def current(self) -> History:
        if self.pack_id != PACK.id:
            raise AuraError(
                "This draft needs its original compatibility pack. Its saved revision is unchanged."
            )
        return History.start(self.versions[self.cursor])

    def separate(self) -> bool:
        """The working revision has fresh identities, so it imports beside the original."""
        return is_copy(History.start(self.versions[0]).current, self.document())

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
        selected = resolve(self.document(), self.selected)
        return View(
            id=sid,
            revision=self.revision,
            mode=self.mode,
            summary=self.summary() if recipe_icon(selected) else None,
            selected=selected.id,
            addon=self.document().addon_version,
            separate=self.mode == "edit" and (self.converted or self.separate()),
            converted=self.converted,
            omitted=self.omitted,
            rebuilt=self.rebuilt,
            nodes=self.node_views(),
            messages=self.messages,
            answers=self.answers,
            pending=self.pending,
            can_undo=self.cursor > 0,
            can_redo=self.cursor + 1 < len(self.versions),
            changes=compare(History.start(self.versions[0]).current, self.document()),
            latest=self.latest,
        )

    def apply(self, proposal: Proposal) -> str:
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
        if not text or re.search(
            r"!(?:WA|FA):|[a-zA-Z0-9()]{90}|\bfunction\s*\(|\baura_env\b|\bsk-or-", text, re.I
        ):
            raise AuraError("Use Import for an export string. Enter a short instruction here.")
        return text

    def select(self, target: str) -> None:
        self.selected = resolve(self.document(), target).id

    def turn(self, request: Turn) -> None:
        text = self.validate_turn(request)
        self.select(request.selected_node)
        answer = next((a for a in self.answers if a.label == text), None)
        self.answers = []
        self.messages.append(Message(role="user", text=text))
        if answer:
            self.ai_history = (self.ai_history + self.messages[-1:])[-4:]
            operations = interpret(answer.command, "root")
            self.propose(
                Proposal(base_revision=request.base_revision, operations=tuple(operations))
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
        proposal = Proposal(base_revision=request.base_revision, operations=tuple(operations))
        self.propose(proposal)

    def propose(self, proposal: Proposal) -> None:
        result = self.apply(proposal)
        changes = compare(self.document(), History.start(result).current)
        if not changes:
            self.say("Those settings already match your icon.")
            return
        self.pending = Pending(id=uuid4().hex, changes=changes)
        self.proposal = proposal
        self.say(" ".join(changes))

    def decide(self, request: Decision) -> None:
        if not self.pending or self.pending.id != request.proposal_id or not self.proposal:
            raise AuraError("That proposal is no longer available.")
        if request.accept:
            updated = self.apply(self.proposal)
            self.versions = self.versions[: self.cursor + 1] + [updated]
            self.cursor += 1
            self.revision += 1
            self.latest = self.pending.changes
            self.say("Applied. You can undo this edit or copy the updated import string.")
        else:
            self.say("Discarded. The icon is unchanged.")
        self.pending = self.proposal = None

    def navigate(self, request: Navigate) -> None:
        if self.pending:
            raise AuraError("Apply or discard the pending change first.")
        index = self.cursor + (-1 if request.direction == "undo" else 1)
        if not 0 <= index < len(self.versions):
            raise AuraError("No revision in that direction.")
        self.latest = compare(
            self.document(),
            History.start(self.versions[index]).current,
            undo=request.direction == "undo",
        )
        self.cursor = index
        self.revision += 1
        self.say(
            ("Undone. " if request.direction == "undo" else "Restored. ") + " ".join(self.latest)
        )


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
