"""Offline turn handling. Only complete, recognised instructions may propose edits."""

import re
from collections.abc import Callable
from typing import Literal, Self
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from .candidate import moonfire, rejuvenation
from .codec import encode
from .compatibility import PACK, Recipe
from .editing import (
    VISIBILITY,
    Caster,
    Countdown,
    Glow,
    History,
    Offset,
    Operation,
    Proposal,
    Resize,
    Visibility,
    WarningColor,
    as_table,
    caster_label,
    effects,
    never_load,
    review,
    timer_label,
    trigger_of,
    visibility,
)
from .paladin import judgement_icon, seal_icon
from .serialization import AuraError

RECIPES: dict[Recipe, Callable[[], str]] = {
    "druid": rejuvenation,
    "seal": seal_icon,
    "moonfire": moonfire,
    "judgement": judgement_icon,
}

type Mode = Literal["create", "edit"]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Start(Input):
    mode: Mode
    recipe: Recipe | None = None
    paste: str | None = Field(default=None, max_length=262144)


class Revision(Input):
    base_revision: int = Field(ge=0)


class Turn(Revision):
    assisted: bool = False
    turn_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,80}$")
    selected_node: Literal["root"] = "root"
    text: str = Field(min_length=1, max_length=300)


class Decision(Revision):
    proposal_id: str
    accept: bool


class Navigate(Revision):
    direction: Literal["undo", "redo"]


class Summary(BaseModel):
    recipe: Recipe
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


class Message(BaseModel):
    role: Literal["user", "assistant"]
    text: str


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
    summary: Summary
    messages: list[Message]
    pending: Pending | None
    can_undo: bool
    can_redo: bool
    changes: tuple[str, ...]
    latest: tuple[str, ...]


def interpret(text: str) -> list[Operation]:
    operations: list[Operation] = []
    for phrase in re.split(r"\s*(?:,|\band\b)\s*", text.lower().strip().rstrip(".")):
        if match := re.fullmatch(
            r"(?:resize|size|make it)(?: to)? (\d{1,4})(?:\s*[x×]\s*(\d{1,4}))?(?: ?px)?", phrase
        ):
            operations.append(
                Resize(op="resize", width=int(match[1]), height=int(match[2] or match[1]))
            )
        elif match := re.fullmatch(
            r"(?:glow|set glow)(?: below| at| to)? (\d{1,4})(?: ?s| seconds?)?", phrase
        ):
            operations.append(Glow(op="set_expiry_glow", below_seconds=int(match[1])))
        elif match := re.fullmatch(r"(?:move|offset)(?: to)? (-?\d{1,5}) (-?\d{1,5})", phrase):
            operations.append(Offset(op="set_screen_offset", x=int(match[1]), y=int(match[2])))
        elif match := re.fullmatch(
            r"(?:move|put)(?: it)? (\d{1,5}) (below|above) cent(?:er|re)", phrase
        ):
            operations.append(
                Offset(
                    op="set_screen_offset",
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
                    mode="active"
                    if "active" in phrase
                    else "missing"
                    if "only" in phrase
                    else "always",
                )
            )
        elif phrase in ("mine only", "any caster"):
            operations.append(
                Caster(op="set_caster", caster="mine" if phrase == "mine only" else "any")
            )
        elif match := re.fullmatch(r"(?:timer|countdown) (off|on|\d{1,3})(?: ?px)?", phrase):
            operations.append(
                Countdown(
                    op="set_countdown",
                    visible=match[1] != "off",
                    size=int(match[1]) if match[1].isdigit() else None,
                )
            )
        elif match := re.fullmatch(r"red (?:below )?(off|\d{1,4})(?: ?s| seconds?)?", phrase):
            operations.append(
                WarningColor(
                    op="set_red_countdown", below_seconds=0 if match[1] == "off" else int(match[1])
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

    @classmethod
    def start(cls, request: Start, *, separate: bool = False) -> Self:
        if request.mode == "edit" and request.paste and request.recipe is None:
            paste = request.paste
        elif request.mode == "create" and request.recipe and request.paste is None:
            paste = RECIPES[request.recipe]()
        else:
            raise AuraError("Choose a recipe to create or paste one standalone icon to edit.")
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
        state.say(state.summary().description)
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

    def export_paste(self) -> str:
        # Revalidate the working revision, never feed the raw import back into the API codec.
        checked = self.current().current.paste
        if self.cursor == 0 and self.original_paste is not None:
            return self.original_paste.strip()
        return checked.strip()

    def summary(self) -> Summary:
        doc = self.current().current
        icon = as_table(doc.original["d"])
        druid = as_table(as_table(icon["load"])["class"])["single"] == "DRUID"
        target = trigger_of(icon)["unit"] == "target"
        recipe: Recipe = (
            ("moonfire" if druid else "judgement") if target else ("druid" if druid else "seal")
        )
        spell = {
            "druid": "your own Rejuvenation on yourself",
            "seal": "your active Paladin seal",
            "moonfire": "Moonfire on your target",
            "judgement": "one matching Judgement on your target",
        }[recipe]
        if target:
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
            description += (
                " Never load is on, so it stays hidden in game until switched off in /fa."
            )
        return Summary(
            recipe=recipe,
            unit="Target" if target else "Player",
            caster=caster_label(icon) if target or druid else "Self",
            visibility=VISIBILITY[mode],
            countdown=timer,
            red_below=red,
            width=numeric("width"),
            height=numeric("height"),
            x=numeric("xOffset"),
            y=numeric("yOffset"),
            glow=glow,
            never_load=disabled,
            addon=doc.addon_version,
            description=description,
        )

    def view(self, sid: str) -> View:
        return View(
            id=sid,
            revision=self.revision,
            mode=self.mode,
            summary=self.summary(),
            messages=self.messages,
            pending=self.pending,
            can_undo=self.cursor > 0,
            can_redo=self.cursor + 1 < len(self.versions),
            changes=review(History.start(self.versions[0]).current, self.current().current),
            latest=self.latest,
        )

    def apply(self, proposal: Proposal) -> str:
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

    def turn(self, request: Turn) -> None:
        text = self.validate_turn(request)
        self.messages.append(Message(role="user", text=text))
        if text.lower().rstrip("?") in {
            "what does it do",
            "what does this do",
            "explain",
            "what does this track",
        }:
            self.say(self.summary().description)
            return
        operations = interpret(text)
        if not operations:
            self.say(
                "Try ‘grey when missing’, ‘countdown 22’, ‘red below 2s’ or the command guide. Nothing changed."
            )
            return
        proposal = Proposal(base_revision=request.base_revision, operations=tuple(operations))
        self.propose(proposal)

    def propose(self, proposal: Proposal) -> None:
        result = self.apply(proposal)
        changes = review(self.current().current, History.start(result).current)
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
        self.latest = review(self.current().current, History.start(self.versions[index]).current)
        self.cursor = index
        self.revision += 1
        self.say(
            ("Undone. " if request.direction == "undo" else "Restored. ") + " ".join(self.latest)
        )
