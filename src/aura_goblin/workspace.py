"""Offline turn handling. Only complete, recognised instructions may propose edits."""

from typing import Literal, Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field, model_validator

from . import (
    aura_filters,
    catalogue,
    class_load,
    cooldowns,
    duration,
    regions,
    resources,
    text_style,
)
from . import borders as icon_borders
from . import conditions as ruleset
from . import icon_style as styles
from .aura_filters import AuraFilters
from .codec import encode
from .commands import interpret
from .compatibility import PACK, DisplayKind, Recipe
from .cooldowns import cooldown_icon
from .copies import is_copy, rename_displays, reserved_names
from .document import GROUPS, Document
from .editing import (
    DEFAULT_POSITION,
    MAX_MEMBERS,
    VISIBILITY,
    AddAura,
    Arrange,
    Offset,
    Proposal,
    Rename,
    Reorder,
    SetBorder,
    SetDuration,
    SetItemSource,
    SetResource,
    TrackCooldown,
    TrackResource,
    TrackSpell,
    as_table,
    aura_ids,
    aura_time_format,
    aura_type_of,
    caster_label,
    describe_layers,
    describe_load,
    describe_properties,
    describe_style,
    effects,
    glow_styles,
    glow_when_missing,
    icon_properties,
    load_filters,
    never_load,
    player_debuff_notice,
    text_layers,
    text_shown,
    timer_label,
    trigger_kind,
    trigger_of,
    visibility,
)
from .groups import editable_display, geometry_fields, geometry_only, is_group, nodes, resolve
from .history import History, apply, compare, create_document
from .hud import default_group_name, unique_name
from .layouts import AuraTimeFormat
from .provenance import version_warning
from .recipes import RECIPES
from .serialization import AuraError, Table
from .spells import MAX_SPELL_ID, aura_label, containing, native_selection, spell_icon
from .spells import resolve as resolve_spell
from .validation import AuraType, DisplayName, NodeId, TurnId

type Mode = Literal["create", "edit"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Start(Input):
    mode: Mode
    recipe: Recipe | None = Field(default=None, min_length=1, max_length=80)
    paste: str | None = Field(default=None, max_length=262144)
    # Only for the any-spell recipe: a catalog key or one exact spell ID.
    spell: str | None = Field(default=None, max_length=200)
    spell_id: int | None = Field(default=None, ge=1, le=MAX_SPELL_ID)
    unit: Literal["player", "target"] = "player"
    aura_type: AuraType | None = None
    caster: Literal["mine", "any"] = "any"
    track: Literal["aura", "cooldown"] = "aura"


class Revision(Input):
    base_revision: int = Field(ge=0)


class Turn(Revision):
    assisted: bool = False
    share: bool = False
    share_langsmith: bool = False
    turn_id: TurnId
    selected_node: NodeId = "root"
    answer_id: str | None = Field(default=None, min_length=1, max_length=80)
    text: str = Field(min_length=1, max_length=1200)


class Decision(Revision):
    proposal_id: str
    accept: bool
    names: dict[NodeId, DisplayName] = Field(default_factory=dict, max_length=MAX_MEMBERS)


class Navigate(Revision):
    direction: Literal["undo", "redo"]
    selected_node: NodeId | None = None


class Summary(BaseModel):
    # The wire key remains stable. Values describe the validated trigger, not a preset.
    recipe: DisplayKind
    resource: resources.ResourceSettings | None = None
    rank_option: str | None = None
    spells: tuple[str, ...] | None = None
    effect: tuple[str, ...] | None = None
    aura_filters: AuraFilters | None = None
    match_by_duration: duration.TotalDuration | None = None
    aura_type: AuraType | None = None
    display: regions.Display | None = None
    # From verified spell data or the supported filter, never from the imported name.
    spell: str
    source: cooldowns.ItemSource | None = None
    activation: cooldowns.Activation | None = None
    inventory_count: cooldowns.ItemId | None = None
    show: cooldowns.Show | None = None
    grey_when: cooldowns.GreyWhen = "never"
    conditions: ruleset.Rules = ()
    player_class: str | None
    width: float
    height: float
    x: float
    y: float
    unit: str
    caster: str
    visibility: str
    countdown: str
    countdown_style: text_style.TextStyle | None = None
    time_format: AuraTimeFormat | None = None
    count_text: text_style.TextStyle | None = None
    red_below: float | None
    glow: float | None
    glow_when_missing: bool = False
    name: bool | None = None
    label: bool | None = None
    never_load: bool
    load: dict[str, bool] = Field(default_factory=dict)
    addon: str | None
    properties: dict[str, bool | float]
    icon_style: styles.IconStyle | None = None
    glow_styles: dict[str, styles.GlowStyle] = Field(default_factory=dict[str, styles.GlowStyle])
    borders: list[icon_borders.Border] = Field(default_factory=list[icon_borders.Border])
    description: str

    def load_settings(self) -> dict[str, bool | str]:
        """Match the public design schema when projecting an existing display."""
        settings: dict[str, bool | str] = dict(self.load)
        if self.player_class:
            settings["class"] = self.player_class
        return settings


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


class Exchange(Input):
    """Historical context only. Never parse an exchange as a source of allowed edits."""

    revision: int
    target: NodeId
    user: str
    outcome: Literal["ask", "explain", "applied", "discarded", "unchanged", "closed"]
    assistant: str | None = None


class AnswerLabel(BaseModel):
    label: str = Field(min_length=1, max_length=80)


class Answer(AnswerLabel):
    """A server-held choice bound to the revision that was shown."""

    proposal: Proposal


class Clarification(BaseModel):
    question: str = Field(max_length=550)
    reply: str = Field(max_length=1200)


class OpenRequest(BaseModel):
    """Only the active question chain. Never infer decisions from the chat transcript."""

    revision: int
    selected_node: NodeId
    request: str = Field(max_length=1200)
    replies: list[Clarification] = Field(default_factory=list[Clarification], max_length=6)
    question: str = Field(max_length=550)
    # Numeric filter options only. A previous lookup never grants a spell ID.
    duration_options: list[float] = Field(default_factory=list[float], max_length=6)

    def advance(self, reply: str, question: str) -> None:
        self.replies.append(Clarification(question=self.question, reply=reply))
        if len(self.replies) > 6:
            # Keep the first clarification, often the actual source of a vague request.
            del self.replies[1]
        self.question = question


class Pending(BaseModel):
    id: str
    changes: tuple[str, ...]
    names: dict[str, str] = Field(default_factory=dict)


class Allowance(BaseModel):
    model: str | None = None
    remaining: int = 0
    available: bool = False
    required_tokens: int = 0
    credit_limit: Literal["visitor", "shared"] | None = None
    resets_at: int | None = None


class View(Allowance):
    langsmith: bool = False
    langsmith_auto: bool = False
    pack_id: str = PACK.id
    catalogue_id: str = catalogue.ID
    feedback_turn: str | None = None
    flagged: bool = False
    id: str
    revision: int
    mode: Mode
    empty: bool
    summary: Summary | None
    selected: str = "root"
    root_name: str | None = None
    addon: str | None = None
    compatibility_warning: str | None = None
    newer_schema: bool = False
    separate: bool = False
    converted: bool = False
    omitted: list[str] = Field(default_factory=list[str])
    rebuilt: list[str] = Field(default_factory=list[str])
    nodes: list[NodeView] = Field(default_factory=list["NodeView"])
    messages: list[Message]
    answers: list[AnswerLabel] = Field(default_factory=list[AnswerLabel])
    answer_id: str | None = None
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


_ORIGINAL_PACK = "fa-1.4.73-m1-cae22b143b80"
_BEFORE_CLASS_EDITING = "fa-1.4.73-catalogue-108a7dad6d49"


class Workspace(BaseModel):
    original_paste: str | None = Field(default=None, repr=False)
    # Sessions written before pack IDs used this first compatibility release.
    pack_id: str = _ORIGINAL_PACK
    catalogue_id: str = catalogue.ID
    ai_history: list[Message] = Field(default_factory=list[Message])
    conversation: list[Exchange] = Field(default_factory=list[Exchange], repr=False)
    open_request: OpenRequest | None = None
    # Proposal reviews can include imported display names. Retain only the player's
    # input for the accepted-turn acknowledgement, never the review or raw document.
    review_request: str | None = Field(default=None, max_length=1200, repr=False)
    review_choice: bool = False
    applied_choice: str | None = Field(default=None, max_length=80)
    acknowledged: bool = False
    mode: Mode
    # None represents the blank revision before the first creation is accepted.
    versions: list[str | None]
    # Exported offsets alone can't distinguish a short row from a partially filled grid.
    layouts: dict[int, Arrange] = Field(default_factory=dict[int, Arrange])
    # Only names known to follow their source are eligible for refresh. Keep this
    # local to each revision. Imports and older sessions have no such records.
    automatic_names: dict[int, set[str]] = Field(default_factory=dict[int, set[str]])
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
    answer_id: str | None = None

    @model_validator(mode="after")
    def _legacy_dialogue(self) -> Self:
        # The preset refactor preserved existing exports. The only catalogue
        # change was exposing the existing Player Class field for editing.
        # Keep outstanding approvals bound to their original rules.
        if (
            self.pack_id == _ORIGINAL_PACK
            and PACK.id == "fa-1.4.73-m1-ce051cfc4bf0"
            and catalogue.ID == "fa-1.4.73-catalogue-d33ecb621591"
            and self.catalogue_id in (_BEFORE_CLASS_EDITING, catalogue.ID)
            and not (self.pending or self.proposal or self.choices)
        ):
            self.pack_id = PACK.id
            self.catalogue_id = catalogue.ID
        # Older sessions copied arbitrary review messages, including imported names,
        # into the model window. Keep their local transcript but do not resend it.
        if "open_request" not in self.model_fields_set and self.ai_history:
            self.ai_history = []
        if self.choices and not self.answer_id:
            self.answer_id = uuid4().hex
        return self

    @classmethod
    def start(cls, request: Start, *, separate: bool = False) -> Self:
        if request.recipe != "spell" and (
            request.spell is not None
            or request.spell_id is not None
            or request.track != "aura"
            or request.aura_type is not None
        ):
            raise AuraError("Use the spell picker to choose a spell.")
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
            if request.aura_type is not None:
                raise AuraError("Only auras have a buff or debuff filter.")
            if bool(request.spell) == bool(request.spell_id):
                raise AuraError("Choose a spell or enter one spell ID.")
            label, player_class, ids = resolve_spell(request.spell or f"id/{request.spell_id}")
            paste = cooldown_icon(label, player_class, ids)
        elif request.mode == "create" and request.recipe == "spell" and request.paste is None:
            paste = spell_icon(
                request.spell,
                request.spell_id,
                target=request.unit == "target",
                aura_type=request.aura_type,
                own_only=request.caster == "mine",
            )
        elif request.mode == "create" and request.recipe in RECIPES and request.paste is None:
            paste = RECIPES[request.recipe]()
        else:
            raise AuraError("Choose a preset or spell, or paste an icon or group to edit.")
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
            name = f"{icon['id']} (copy)"
            paste = encode({**original, "d": {**icon, "id": name}})
        state = cls(mode=request.mode, versions=[paste], pack_id=PACK.id)
        if request.mode == "create" and not separate:
            state.automatic_names[0] = {d.uid for d in state.document().displays if d.uid}
        state.say(state.description())
        return state

    def say(self, text: str) -> None:
        self.messages.append(Message(role="assistant", text=text))
        self.messages = self.messages[-40:]

    @property
    def scope(self) -> str:
        # The UI uses node_1 for the root of a group and root for a standalone.
        return "root" if self.selected == "node_1" else self.selected

    def _clear_dialogue(self) -> None:
        """Expire choices and active references. The session transcript survives."""
        self.ai_history = []
        self.open_request = None
        self.clear_choices()
        self.review_request = None
        self.review_choice = False
        self.applied_choice = None
        self.acknowledged = False

    def remember(
        self, request: str, answer: str, *, question: bool, new_request: bool = False
    ) -> None:
        """Record an assisted exchange, independently of the local UI message log."""
        if new_request or self.acknowledged:
            self.ai_history = []
            self.open_request = None
            self.acknowledged = False
        if blocked_input(answer) or blocked_input(request):
            return
        self.conversation.append(
            Exchange(
                revision=self.revision,
                target=self.scope,
                user=request,
                outcome="ask" if question else "closed" if new_request else "explain",
                assistant=answer,
            )
        )
        if new_request and not question:
            # An explicit closure can itself repeat the source being abandoned.
            return
        self.ai_history = self.ai_history[-2:] + [
            Message(role="user", text=request),
            Message(role="assistant", text=answer),
        ]
        if not question:
            return
        current = self.open_request
        if current and current.revision == self.revision and current.selected_node == self.scope:
            current.advance(request, answer)
        else:
            self.open_request = OpenRequest(
                revision=self.revision, selected_node=self.scope, request=request, question=answer
            )

    def _follow_selection(self, destination: Document) -> None:
        """A node number can identify a different member after reordering."""
        if self.empty or self.scope == "root":
            return
        original = self.document()
        prior = resolve(original, self.selected)
        if is_copy(original, destination):
            # Separate copies replace every UID but keep positions unchanged.
            return
        self.selected = next(
            (node.id for node in nodes(destination) if node.display.uid == prior.display.uid),
            "root",
        )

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
        if self.pack_id != PACK.id or self.catalogue_id != catalogue.ID:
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
        """Settings of a supported standalone display or group member."""
        doc = self.document()
        node = resolve(doc, target or self.selected)
        if not editable_display(node):
            raise AuraError("This display supports size and position only.")
        return summarize(node.data, doc.addon_version)

    def description(self) -> str:
        doc = self.document()
        if geometry_only(doc):
            fields = geometry_fields(doc, nodes(doc)[0])
            available = " and ".join(sorted(fields, reverse=True))
            return f"I can edit the {available} of this display. Its other settings are unverified."
        if not is_group(doc):
            return self.summary("root").description
        members = nodes(doc)[1:]
        text = f"This group has {len(members)} displays. Select one to edit it."
        legacy = [
            member.label
            for member in members
            if member.display.region not in GROUPS and class_load.inactive(member.data.get("load"))
        ]
        if legacy:
            text += (
                " The legacy class field is inactive on "
                + ", ".join(legacy)
                + ". Set Player Class on those displays here or in /fa to restrict loading."
            )
        node = resolve(doc, self.selected)
        if node.position:
            text += f" {node.label} is selected."
            if editable_display(node):
                text += " " + summarize(node.data, doc.addon_version).description
        return text

    def node_views(self) -> list[NodeView]:
        if self.empty:
            return []
        doc = self.document()
        if not is_group(doc) and not geometry_only(doc):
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

            editable = editable_display(node)
            fields = geometry_fields(doc, node) if doc.newer_schema and not editable else None
            views.append(
                NodeView(
                    id=node.id,
                    name=node.display.name[:80],
                    region=node.display.region,
                    depth=depth[node.id],
                    parent=parent,
                    width=number("width") if fields is None or "size" in fields else None,
                    height=number("height") if fields is None or "size" in fields else None,
                    x=number("xOffset") if fields is None or "position" in fields else None,
                    y=number("yOffset") if fields is None or "position" in fields else None,
                    summary=summarize(node.data, doc.addon_version) if editable else None,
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
            summary=self.summary() if selected and editable_display(selected) else None,
            selected=selected.id if selected else "root",
            root_name=doc.displays[0].name if doc else None,
            addon=doc.addon_version if doc else None,
            compatibility_warning=version_warning(doc) if doc else None,
            newer_schema=doc.newer_schema if doc else False,
            separate=self.mode == "edit" and (self.converted or self.separate()),
            converted=self.converted,
            omitted=self.omitted,
            rebuilt=self.rebuilt,
            nodes=self.node_views(),
            messages=self.messages,
            answers=[AnswerLabel(label=c.label) for c in self.choices],
            answer_id=self.answer_id if self.choices else None,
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
        if self.catalogue_id != catalogue.ID:
            raise AuraError("This draft needs its original FA catalogue.")
        if self.empty:
            if proposal.base_revision != self.revision or self.pack_id != PACK.id:
                raise AuraError("This draft changed. Reload before creating an aura.")
            return create_document(proposal).paste
        if self.mode != "create" and any(
            isinstance(op, TrackSpell | TrackCooldown | TrackResource) for op in proposal.operations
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
        after = current.apply(proposal).current
        return self._refresh_names(current.current, after, proposal).paste

    def _refresh_names(self, before: Document, after: Document, proposal: Proposal) -> Document:
        automatic = self.automatic_names.get(self.cursor)
        if not automatic:
            return after
        by_uid = {n.display.uid: n for n in nodes(after)}
        suggestions: dict[str, str] = {}
        for op in proposal.operations:
            if not isinstance(
                op,
                SetItemSource
                | TrackSpell
                | TrackCooldown
                | TrackResource
                | SetDuration
                | SetResource,
            ):
                continue
            prior = resolve(before, op.target)
            uid = prior.display.uid
            if uid not in automatic:
                continue
            current = by_uid[uid]
            if isinstance(op, SetItemSource) and cooldowns.item_source(prior.data) == op.source:
                continue
            if isinstance(
                op, TrackSpell | TrackCooldown | TrackResource | SetDuration | SetResource
            ) and trigger_of(prior.data) == trigger_of(current.data):
                continue
            if not isinstance(op, SetDuration | SetResource) and op.display_name:
                name = op.display_name
            elif isinstance(op, SetItemSource | TrackCooldown) and op.source:
                name = cooldowns.item_label(op.source, include_id=False)
            else:
                name = summarize(current.data, after.addon_version).spell
            suggestions[current.display.name] = name
        if not suggestions:
            return after
        # Release every changing name together so swapping two sources needs no suffix.
        taken = reserved_names(after) - suggestions.keys()
        changes: dict[str, str] = {}
        for previous, suggestion in suggestions.items():
            changes[previous] = unique_name(suggestion, taken)
            taken.add(changes[previous])
        root, *children = after.displays
        if children and root.uid in automatic and root.name == before.displays[0].name:
            names = [changes.get(d.name, d.name) for d in children]
            changes[root.name] = unique_name(default_group_name(names), taken - {root.name})
        return rename_displays(after, changes)

    def _next_automatic_names(
        self, after: Document, proposal: Proposal, request: Decision
    ) -> set[str]:
        if any(op.op == "make_copy" for op in proposal.operations):
            return set()
        automatic = self.automatic_names.get(self.cursor, set()).copy()
        additions = [op for op in proposal.operations if isinstance(op, AddAura)]
        if additions:
            for display, op in zip(after.displays[-len(additions) :], additions, strict=True):
                if display.uid and not op.player_named:
                    automatic.add(display.uid)
        first = proposal.operations[0]
        if isinstance(first, TrackSpell | TrackCooldown | TrackResource):
            uid = after.displays[1 if is_group(after) else 0].uid
            if uid and first.player_named:
                automatic.discard(uid)
            elif uid and self.empty:
                automatic.add(uid)
        # A suggested group title describes the whole HUD. Only the locally
        # derived fallback title depends on individual source names.
        if (
            additions
            and not additions[0].group_name
            and (self.empty or not is_group(self.document()))
            and (root_uid := after.displays[0].uid)
        ):
            automatic.add(root_uid)
        manual = {op.target for op in proposal.operations if isinstance(op, Rename)}
        for target in manual | request.names.keys():
            if uid := resolve(after, target).display.uid:
                automatic.discard(uid)
        return automatic

    def clear_choices(self) -> None:
        self.choices = []
        self.answer_id = None

    def offer(self, choices: list[Answer]) -> None:
        self.choices = choices
        self.answer_id = uuid4().hex if choices else None

    def choice(self, request: Turn, text: str) -> Answer | None:
        """Buttons include the question ID. Older clients can still type a label."""
        answer = next((a for a in self.choices if a.label == text), None)
        if request.answer_id and (request.answer_id != self.answer_id or answer is None):
            raise AuraError("That question has changed. Reload to see the current choices.")
        scope = "root" if request.selected_node == "node_1" else request.selected_node
        if answer and (scope != self.scope or answer.proposal.base_revision != self.revision):
            raise AuraError("That answer was offered for a different selection or revision.")
        return answer

    def validate_turn(self, request: Turn) -> str:
        if request.base_revision != self.revision:
            raise AuraError("This draft changed. Reload to see the current revision.")
        if self.pending:
            raise AuraError("Apply or discard the pending change first.")
        text = request.text.strip()
        if not text or blocked_input(text):
            raise AuraError("Use Import for an export string. Enter a short instruction here.")
        self.choice(request, text)
        return text

    def select(self, target: str) -> None:
        if self.empty:
            if target != "root":
                raise AuraError("There are no displays to select yet.")
            return
        selected = resolve(self.document(), target).id
        if selected != ("node_1" if self.selected == "root" else self.selected):
            self._clear_dialogue()
        self.selected = selected

    def turn(self, request: Turn) -> None:
        text = self.validate_turn(request)
        answer = self.choice(request, text)
        self.select(request.selected_node)
        self.clear_choices()
        self.messages.append(Message(role="user", text=text))
        if answer:
            self.propose(answer.proposal)
            if self.pending:
                self.review_request = text
                self.review_choice = True
            return
        if self.empty:
            self.say(
                "Use DeepSeek for free chat, or start locally with a preset or the spell picker."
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

    def preview(self, proposal: Proposal) -> tuple[Proposal, Document, tuple[str, ...]]:
        """Use the same verified changes for answer buttons and for the review."""
        # Recalculate edge gaps when a larger display moves into a smaller slot.
        if (
            self.layout
            and len(proposal.operations) == 1
            and isinstance(proposal.operations[0], Reorder)
        ):
            proposal = Proposal(
                base_revision=proposal.base_revision, operations=(*proposal.operations, self.layout)
            )
        result = self.apply(proposal)
        after = History.start(result).current
        changes = creation_review(after) if self.empty else compare(self.document(), after)
        if not changes and (layout := self._next_layout(proposal)) and layout != self.layout:
            # The first row of a grid can occupy exactly the current row's slots.
            pattern = f"a {layout.layout}"
            if layout.layout == "grid":
                alignment = "centred" if layout.alignment == "center" else "left-aligned"
                pattern = f"a grid with {layout.columns} columns and {alignment} rows"
            changes = (
                f"For future additions, use {pattern}. Leave {layout.spacing} px between displays.",
            )
        return proposal, after, changes

    def remember_change(
        self, request: str, outcome: Literal["applied", "discarded", "unchanged"]
    ) -> None:
        # Local review lines and display names can contain untrusted imported text.
        if not blocked_input(request):
            self.conversation.append(
                Exchange(
                    revision=self.revision,
                    target=self.scope,
                    user=request,
                    outcome=outcome,
                )
            )

    def propose(self, proposal: Proposal) -> None:
        proposal, after, changes = self.preview(proposal)
        self._clear_dialogue()
        if not changes:
            if all(
                isinstance(op, SetBorder) and op.border.visible is False
                for op in proposal.operations
            ):
                self.say(
                    "No visible ForeverAuras border changed. Zoom crops the artwork. If you use a Masque skin, its frame is controlled in Masque."
                )
                return
            self.say("Those settings already match your icon.")
            return
        # Only expose new or explicitly renamed entries for review. Imported names
        # remain local to the editor and never appear in the model's transcript.
        previous = {} if self.empty else {d.uid: d.name for d in self.document().displays}
        names = {
            n.id: n.display.name
            for n in nodes(after)
            if previous.get(n.display.uid) != n.display.name
        }
        self.pending = Pending(id=uuid4().hex, changes=changes, names=names)
        self.proposal = proposal
        self.say("\n".join(changes))

    def decide(self, request: Decision) -> None:
        if not self.pending or self.pending.id != request.proposal_id or not self.proposal:
            raise AuraError("That proposal is no longer available.")
        if request.accept:
            updated = self.apply(self.proposal)
            if request.names:
                if not request.names.keys() <= self.pending.names.keys():
                    raise AuraError("Only names in this review can be changed.")
                overrides = Proposal(
                    base_revision=self.revision,
                    operations=tuple(
                        Rename(op="rename", target=target, display_name=name)
                        for target, name in request.names.items()
                    ),
                )
                updated = apply(History.start(updated).current, overrides).paste
            original = self.versions[0]
            if (
                original
                and self.mode == "edit"
                and (
                    self.separate() or any(op.op == "make_copy" for op in self.proposal.operations)
                )
                and not is_copy(History.start(original).current, History.start(updated).current)
            ):
                raise AuraError("A separate copy needs different names from the original.")
            destination = History.start(updated).current
            automatic = self._next_automatic_names(destination, self.proposal, request)
            if self.review_request:
                self.remember_change(self.review_request, "applied")
            if self.scope != "root":
                self._follow_selection(destination)
            layout = self._next_layout(self.proposal)
            self.automatic_names = {
                i: names for i, names in self.automatic_names.items() if i <= self.cursor
            }
            self.layouts = {i: value for i, value in self.layouts.items() if i <= self.cursor}
            self.versions = self.versions[: self.cursor + 1] + [updated]
            self.cursor += 1
            if automatic:
                self.automatic_names[self.cursor] = automatic
            if layout:
                self.layouts[self.cursor] = layout
            self.revision += 1
            self.latest = self.pending.changes
            if self.review_request:
                self.ai_history = [
                    Message(role="user", text=self.review_request),
                    Message(role="assistant", text="Applied. See the current draft for settings."),
                ]
                self.acknowledged = True
                if self.review_choice:
                    self.applied_choice = self.review_request
            self.say("Applied. You can undo this edit or copy the updated import string.")
        else:
            if self.review_request:
                self.remember_change(self.review_request, "discarded")
            self._clear_dialogue()
            self.say("Discarded. The draft is unchanged.")
        self.review_request = None
        self.review_choice = False
        self.pending = self.proposal = None

    def navigate(self, request: Navigate) -> None:
        if self.pending:
            raise AuraError("Apply or discard the pending change first.")
        index = self.cursor + (-1 if request.direction == "undo" else 1)
        if not 0 <= index < len(self.versions):
            raise AuraError("No revision in that direction.")
        if request.selected_node:
            self.select(request.selected_node)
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
            self._follow_selection(destination)
        self._clear_dialogue()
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
        label = "icons" if all(child.display.region == "icon" for child in children) else "displays"
        lines.append(
            f"HUD with {len(children)} {label} at ({root.data['xOffset']}, {root.data['yOffset']})."
        )
    for index, node in enumerate(children or [root], 1):
        icon = summarize(node.data, doc.addon_version)
        prefix = f"{index}. " if children else ""
        lines.append(
            f"{prefix}{icon.description} Size {icon.width:g} × {icon.height:g} px at ({icon.x:g}, {icon.y:g})."
        )
    return tuple(lines)


def _summarize_cooldown(icon: Table, addon: str | None) -> Summary:
    label = cooldowns.label(icon)
    source = cooldowns.item_source(icon)
    activation = cooldowns.activation_of(icon)
    inventory_count = cooldowns.inventory_count(icon)
    load = as_table(icon.get("load"))
    single = class_load.read(load)
    show = cooldowns.show(icon)
    display = regions.display_of(icon)
    properties = {} if display else icon_properties(icon)
    subject = "This display" if display else "This icon"
    if isinstance(source, cooldowns.EquipmentSlot):
        description = f"{subject} follows the cooldown of the item in {label} as you swap gear. "
    elif isinstance(source, cooldowns.Item):
        description = f"{subject} tracks the cooldown of {label} by ID regardless of slot. "
    else:
        description = f"{subject} shows the cooldown of {label}. "
    description += {
        "cooldown": "It appears only while the item is on cooldown."
        if source
        else "It appears only while the spell is on cooldown.",
        "ready": "It appears only when the spell is ready.",
        "always": "" if activation else "It stays visible while loaded.",
    }[show]
    grey = cooldowns.grey_when(icon)
    if grey != "never":
        description = description.rstrip() + " " + cooldowns.GREY_LABEL[grey]
    if activation:
        description = (
            description.rstrip() + f" Show only if {cooldowns.describe_activation(activation)}."
        )
    if inventory_count is not None:
        description = description.rstrip() + " " + cooldowns.describe_count(inventory_count)
    layers = text_layers(icon)
    for detail in describe_layers(icon):
        description = description.rstrip() + " " + detail
    if source:
        description += " " + cooldowns.ITEM_LIMITS
    description += regions.describe_display(display) if display else describe_properties(properties)
    filters = load_filters(icon)
    description += class_load.describe(load) + describe_load(filters)
    disabled = never_load(icon)
    if disabled:
        description += " Never load is on, so it stays hidden in game until switched off in /fa."

    def numeric(key: str) -> float:
        value = icon[key]
        assert isinstance(value, int | float)
        return float(value)

    rules = ruleset.split(icon)[1]
    for detail in ruleset.describe(rules):
        description += " " + detail
    return Summary(
        conditions=rules,
        recipe="cooldown",
        display=display,
        spell=label,
        source=source,
        activation=activation,
        inventory_count=inventory_count,
        show=show,
        grey_when=grey,
        player_class=single,
        unit="Player",
        caster="Self",
        visibility=cooldowns.visibility_label(icon),
        countdown="Off" if display else timer_label(icon),
        countdown_style=layers.get("countdown"),
        count_text=layers.get("count_text"),
        red_below=None,
        width=numeric("width"),
        height=numeric("height"),
        x=numeric("xOffset"),
        y=numeric("yOffset"),
        glow=None,
        never_load=disabled,
        load=filters,
        addon=addon,
        properties=properties,
        icon_style=styles.read(icon),
        glow_styles=glow_styles(icon),
        borders=icon_borders.styles(icon),
        description=description,
    )


def summarize(icon: Table, addon: str | None) -> Summary:
    kind = trigger_kind(icon)
    if kind == "cooldown":
        return _summarize_cooldown(icon, addon)
    if kind == "resource":
        settings = resources.read(icon)
        view = regions.display_of(icon)
        assert view and settings.unit
        native_load = as_table(icon["load"])
        flags = load_filters(icon)
        _, rules = ruleset.split(icon)
        info = resources.describe(settings) + regions.describe_display(view, resource=True)
        if rules:
            info += " " + " ".join(ruleset.describe(rules))
        info += class_load.describe(native_load) + describe_load(flags)
        if never_load(icon):
            info += " Never load is on, so it stays hidden in game until switched off in /fa."
        dimensions = [
            float(v)
            for v in (icon["width"], icon["height"], icon["xOffset"], icon["yOffset"])
            if isinstance(v, int | float)
        ]
        return Summary(
            recipe="resource",
            resource=settings,
            conditions=rules,
            display=view,
            spell=resources.label(settings),
            player_class=class_load.read(native_load),
            unit=settings.unit.title(),
            caster="N/A",
            visibility="While filters match" if settings.filters else "While unit exists",
            countdown="Off",
            red_below=None,
            glow=None,
            width=dimensions[0],
            height=dimensions[1],
            x=dimensions[2],
            y=dimensions[3],
            never_load=never_load(icon),
            load=flags,
            addon=addon,
            properties={},
            description=info,
        )
    trigger = trigger_of(icon)
    target = trigger["unit"] == "target"
    aura_type = aura_type_of(trigger)
    total = duration.read(trigger)
    selection = native_selection(trigger)
    rank_option = None
    if not total and not selection:
        ids = aura_ids(icon)
        if (
            len(ids) == 1
            and (known := containing(ids[0]))
            and len(known.ids) > 1
            and known.key not in PACK.effects
        ):
            rank_option = known.key
    if total:
        label = f"{aura_type.title()} with {total.label()}"
        spell = f"a {aura_type} with {total.label()}" + (
            " on your target" if target else " on yourself"
        )
    else:
        label = selection.label if selection else aura_label(aura_ids(icon))
        spell = label + (" on your target" if target else " on yourself")
        if not target and aura_type == "debuff":
            spell = label + " as a debuff on yourself"
        elif target and aura_type == "buff":
            spell = label + " as a buff on a friendly target"
    load = as_table(icon.get("load"))
    single = class_load.read(load)
    spell += " (your casts only)" if caster_label(icon) == "Mine only" else " (any caster)"

    def numeric(key: str) -> float:
        value = icon[key]
        assert isinstance(value, int | float)
        return float(value)

    display = regions.display_of(icon)
    glow, red = (None, None) if display else effects(icon)
    mode = visibility(icon)
    timer = "Off" if display else timer_label(icon)
    description = f"This icon tracks {spell}. "
    if display:
        description = f"This display tracks {spell} while active." + regions.describe_display(
            display
        )
    elif mode == "missing":
        description += "It appears only when missing. Timers and expiry glow are inactive."
        for detail in icon_borders.describe(icon) + describe_style(icon):
            description += " " + detail
    else:
        description += (
            "It disappears on expiry." if mode == "active" else "It stays grey when missing."
        )
        if glow:
            description += f" It glows below {glow:g} seconds."
        description += f" Countdown: {timer}."
        for detail in describe_layers(icon):
            description += " " + detail
        if red:
            description += f" The countdown turns red below {red:g} seconds."
    missing_glow = not display and glow_when_missing(icon)
    if missing_glow:
        description += " It glows while the aura is missing."
    if selection and selection.kind == "rank":
        description += " ForeverAuras can also match same-name variants."
    if total:
        description += " " + duration.WARNING
    elif not target and aura_type == "debuff":
        description += " " + player_debuff_notice(icon, selection)
    properties_filter = aura_filters.read(trigger_of(icon))
    if properties_filter:
        description += " The aura filters " + properties_filter.describe() + "."
    properties = {} if display else icon_properties(icon)
    if not display:
        description += describe_properties(properties)
    filters = load_filters(icon)
    description += class_load.describe(load) + describe_load(filters)
    disabled = never_load(icon)
    if disabled:
        description += " Never load is on, so it stays hidden in game until switched off in /fa."
    rules = ruleset.split(icon)[1]
    for detail in ruleset.describe(rules):
        description += " " + detail
    return Summary(
        conditions=rules,
        recipe=kind,
        rank_option=rank_option,
        spells=selection.keys if selection and selection.kind == "rank" else None,
        effect=selection.effects if selection and selection.kind == "effect" else None,
        match_by_duration=total,
        aura_filters=properties_filter,
        aura_type=aura_type,
        display=display,
        spell=label[:1].upper() + label[1:],
        player_class=single,
        unit="Target" if target else "Player",
        caster=caster_label(icon),
        visibility=VISIBILITY[mode],
        countdown=timer,
        countdown_style=text_layers(icon).get("countdown"),
        time_format=aura_time_format(icon),
        name=None if display else text_shown(icon, "name"),
        label=None if display else text_shown(icon, "label"),
        red_below=red,
        width=numeric("width"),
        height=numeric("height"),
        x=numeric("xOffset"),
        y=numeric("yOffset"),
        glow=glow,
        glow_when_missing=missing_glow,
        never_load=disabled,
        load=filters,
        addon=addon,
        properties=properties,
        icon_style=styles.read(icon),
        glow_styles=glow_styles(icon),
        borders=icon_borders.styles(icon),
        description=description,
    )
