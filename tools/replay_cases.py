"""Read-only replay of generated LangSmith snapshots in isolated sessions."""

import argparse
import os
import sqlite3
from contextlib import closing, contextmanager
from decimal import Decimal
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from typing import Annotated, Literal, Self
from unittest.mock import patch

from fastapi.testclient import TestClient
from pydantic import Field, TypeAdapter, model_validator

from aura_goblin import (
    aura_filters,
    catalogue,
    cooldowns,
    duration,
    gamedata,
    inference,
    regions,
    text_style,
    traces,
)
from aura_goblin.api import create_app
from aura_goblin.codec import decode
from aura_goblin.compatibility import PACK
from aura_goblin.design import Create
from aura_goblin.validation import NodeId
from aura_goblin.workspace import Input, Summary, summarize

CASES = Path(__file__).resolve().parents[1] / "tests" / "reviewed"
type SummaryChecks = dict[
    str,
    str
    | bool
    | int
    | float
    | list[str]
    | dict[str, bool]
    | regions.Display
    | duration.TotalDuration
    | aura_filters.AuraFilters
    | text_style.TextStyle
    | None,
]


class IconChecks(Input):
    summary: SummaryChecks = Field(default_factory=dict)
    properties: dict[str, bool | float] = Field(default_factory=dict)
    source: cooldowns.ItemSource | None = None
    activation: cooldowns.Activation | None = None

    @model_validator(mode="after")
    def check_expected(self) -> Self:
        supported = Summary.model_fields.keys() - {
            "description",
            "properties",
            "source",
            "activation",
        }
        if self.summary.keys() - supported:
            raise ValueError("Unknown summary check.")
        for key, value in self.summary.items():
            if isinstance(value, list) and (
                key not in ("spells", "effect")
                or not 1 <= len(value) <= 64
                or len(set(value)) != len(value)
            ):
                raise ValueError("Invalid list of aura filters.")
        load = self.summary.get("load", {})
        if not isinstance(load, dict) or load.keys() - set(catalogue.LOAD_IDS):
            raise ValueError("Expected supported load flags.")
        if (display := self.summary.get("display")) is not None and not isinstance(
            display, regions.Bar | regions.Text
        ):
            raise ValueError("Expected a bar or text display.")
        for key in ("countdown_style", "count_text"):
            if (style := self.summary.get(key)) is not None:
                self.summary[key] = text_style.TextStyle.model_validate(style)
        for key, cls in (
            ("match_by_duration", duration.TotalDuration),
            ("aura_filters", aura_filters.AuraFilters),
        ):
            if self.summary.get(key) is not None and not isinstance(self.summary[key], cls):
                raise ValueError("Invalid aura check.")
        if any(
            isinstance(
                value,
                dict
                | regions.Bar
                | regions.Text
                | duration.TotalDuration
                | aura_filters.AuraFilters
                | text_style.TextStyle,
            )
            for key, value in self.summary.items()
            if key
            not in (
                "load",
                "display",
                "match_by_duration",
                "aura_filters",
                "countdown_style",
                "count_text",
            )
        ):
            raise ValueError("Unexpected nested check.")
        if (count := self.summary.get("inventory_count")) is not None:
            TypeAdapter(cooldowns.ItemId).validate_python(count, strict=True)
        if self.properties:
            catalogue.validate_properties(self.properties)
        if (
            "spell" not in self.summary
            and not self.source
            and not self.summary.get("match_by_duration")
        ):
            raise ValueError("Specify the expected spell or item source.")
        return self


MAX_STEPS = 5
type Outcome = Literal["propose", "ask", "explain"]


class Step(Input):
    request: str = Field(min_length=1, max_length=1200)
    selected_node: NodeId = "root"
    accept: bool = True


class Scenario(Input):
    """Only player inputs belong to the evaluation target."""

    starter: Create | None = None
    steps: list[Step] = Field(default_factory=list, max_length=MAX_STEPS)
    selected_node: NodeId = "root"


class ExpectedCase(traces.CapabilityCase, Scenario):
    """Human-authored checks shared by local replays and LangSmith examples."""

    expected_steps: list[Outcome] = Field(default_factory=list, max_length=MAX_STEPS)
    answer_contains: list[str] = Field(default_factory=list, max_length=5)
    answer_item_examples: dict[str, int] = Field(default_factory=dict, max_length=5)
    summary: SummaryChecks = Field(default_factory=dict)
    properties: dict[str, bool | float] = Field(default_factory=dict)
    # The top-level source identifies the reviewed request, not the tracked item.
    item_source: cooldowns.ItemSource | None = None
    activation: cooldowns.Activation | None = None
    members: list[IconChecks] | None = Field(default=None, min_length=2, max_length=23)

    def standalone(self) -> IconChecks:
        return IconChecks(
            summary=self.summary,
            properties=self.properties,
            source=self.item_source,
            activation=self.activation,
        )

    @model_validator(mode="after")
    def check_design(self) -> Self:
        if len(self.steps) != len(self.expected_steps):
            raise ValueError("Each earlier turn needs an expected decision.")
        if self.answer_contains and (
            self.expected == "propose" or any(not part.strip() for part in self.answer_contains)
        ):
            raise ValueError("Only chat answers support nonempty text checks.")
        for term, minimum in self.answer_item_examples.items():
            if self.expected == "propose" or not gamedata.normalize(term) or not 1 <= minimum <= 12:
                raise ValueError("Require 1–12 named item examples in a chat answer.")
        single = self.summary or self.properties or self.item_source or self.activation
        if self.expected != "propose" and (single or self.members):
            raise ValueError("Only proposals can carry export checks.")
        if self.members and single:
            raise ValueError("Choose either a HUD or a standalone icon.")
        if self.expected == "propose" and not self.members:
            self.standalone()
        return self


class Script(Input):
    """A synthetic response for offline, isolated replay."""

    offline_queries: (
        Annotated[list[inference.GameQuery], Field(max_length=6)]
        | Annotated[list[str], Field(max_length=6)]
    ) = Field(default_factory=list)
    offline: inference.Reply = Field(discriminator="kind")

    async def respond(self, prompt: str) -> inference.Result:
        """Exercise the real turn handler and approval path with a scripted response."""
        if self.offline_queries and not isinstance(self.offline_queries[0], str):
            # Replay typed searches through the live tool, including family
            # discovery, its single reservation and the turn's result limits.
            scope = inference.TurnScope(prompt)
            inference.search_game(SimpleNamespace(run_step=1, deps=scope), self.offline_queries)
            return inference.Result(
                self.offline, 500, Decimal("0.0001"), requests=2, hits=scope.hits
            )
        # Legacy string queries grant individual client IDs from both tables.
        hits = gamedata.current().search("both", self.offline_queries)
        return inference.Result(self.offline, 500, Decimal("0.0001"), hits=hits)


class ConversationScript(Script):
    offline_steps: list[Script] = Field(default_factory=list, max_length=MAX_STEPS)


class ReviewedCase(ExpectedCase, ConversationScript):
    stage: Literal["draft", "capability", "regression"]

    @model_validator(mode="after")
    def check_reply(self) -> Self:
        if [s.offline.kind for s in self.offline_steps] != self.expected_steps:
            raise ValueError("Provide a matching synthetic reply for every earlier turn.")
        if self.offline.kind != self.expected:
            raise ValueError("The synthetic reply must exercise the expected decision.")
        return self


class ReplayFailure(Exception):
    pass


def observe(
    client: TestClient,
    request: str,
    path: Path,
    starter: Create | None = None,
    *,
    steps: list[Step] | None = None,
    selected_node: str = "root",
) -> dict:
    """Run a fresh draft, optionally applying a synthetic starting design without a model call."""
    start = client.post("/sessions", json={"mode": "create"})
    if start.status_code != 201:
        raise ReplayFailure(f"start HTTP {start.status_code}")
    sid = start.json()["id"]
    url = "/sessions/" + sid

    def post(endpoint, **fields):
        response = client.post(url + endpoint, json=fields)
        if response.status_code != 200:
            raise ReplayFailure(f"{endpoint} HTTP {response.status_code}")
        return response.json()

    revision = 0
    if starter:
        setup = post(
            "/customize",
            base_revision=0,
            catalogue_id=catalogue.ID,
            design=starter.model_dump(mode="json", exclude_unset=True),
        )
        post("/decisions", proposal_id=setup["pending"]["id"], accept=True, base_revision=0)
        revision = 1
    earlier = steps or []
    outcomes = []
    requests = tokens = 0
    cost = Decimal(0)
    repair = False
    for index, step in enumerate([*earlier, Step(request=request, selected_node=selected_node)]):
        turn_id = f"case-{index}"
        view = post(
            "/turns",
            text=step.request,
            assisted=True,
            turn_id=turn_id,
            base_revision=revision,
            selected_node=step.selected_node,
        )
        with closing(sqlite3.connect(path)) as db:
            row = db.execute(
                """SELECT outcome, requests, tokens, usd, assisted_repairs.trace_id IS NOT NULL
                   FROM assisted_traces LEFT JOIN assisted_repairs USING(trace_id)
                   WHERE session=? AND turn_id=?""",
                (sid, turn_id),
            ).fetchone()
        if not row or None in row:
            raise ReplayFailure("incomplete usage or outcome")
        outcome, calls, used, usd, repaired = row
        requests += calls
        tokens += used
        cost += Decimal(usd)
        repair |= bool(repaired)
        if view["empty"] != (revision == 0) or view["revision"] != revision:
            raise ReplayFailure("unexpected change before approval")
        if bool(view["pending"]) != (outcome == "propose"):
            raise ReplayFailure("proposal does not match decision")
        if outcome == "propose":
            view = post(
                "/decisions",
                proposal_id=view["pending"]["id"],
                accept=step.accept,
                base_revision=revision,
            )
            revision += int(step.accept)
            if view["revision"] != revision:
                raise ReplayFailure("unexpected revision after review")
        outcomes.append(outcome)

    result = dict(
        decision=outcomes[-1],
        prior_decisions=outcomes[:-1],
        requests=requests,
        repair=repair,
        tokens=tokens,
        usd=str(cost),
    )
    print(f"{outcomes} requests={requests} repair={repair} tokens={tokens} usd={cost}")
    if outcomes[-1] != "propose":
        result["answer"] = view["messages"][-1]["text"]
        if view["answers"]:
            result["answer_labels"] = [option["label"] for option in view["answers"]]
        return result
    document = decode(post("/export", base_revision=revision)["paste"])
    approved = view
    children = document.get("c", {})
    group = document["d"].get("regionType") == "group"
    if group != bool(children) or (not group and not approved["summary"]):
        raise ReplayFailure("inconsistent export")
    icons = [children[i] for i in range(1, len(children) + 1)] if group else [document["d"]]
    result["icons"] = [
        {
            "summary": summarize(icon, None).model_dump(
                mode="json", exclude={"description", "properties"}
            ),
            "properties": {key: icon[key] for key in catalogue.PROPERTY_IDS if key in icon},
        }
        for icon in icons
    ]
    result["group"] = group
    return result


def check_output(case: ExpectedCase, result: dict) -> None:
    if result.get("prior_decisions", []) != case.expected_steps:
        raise ReplayFailure("unexpected earlier decision")
    if result.get("decision") != case.expected:
        raise ReplayFailure("unexpected decision")
    if case.expected != "propose":
        if any(
            s.casefold() not in result.get("answer", "").casefold() for s in case.answer_contains
        ):
            raise ReplayFailure("missing expected answer text")
        if case.answer_item_examples:
            names = {
                name
                for line in [result.get("answer", ""), *result.get("answer_labels", [])]
                for name in gamedata.current().items.exact(line)
            }
            for term, minimum in case.answer_item_examples.items():
                token = f" {gamedata.normalize(term)} "
                if sum(token in f" {gamedata.normalize(n)} " for n in names) < minimum:
                    raise ReplayFailure("missing distinct catalogue item examples")
        return
    icons = result["icons"]
    if case.members:
        if not result["group"] or len(icons) != len(case.members):
            raise ReplayFailure("unexpected HUD size or type")
        for index, (checks, icon) in enumerate(zip(case.members, icons, strict=True), 1):
            try:
                check_icon(checks, icon)
            except ReplayFailure as exc:
                raise ReplayFailure(f"member {index} {exc}") from exc
    else:
        if result["group"] or len(icons) != 1:
            raise ReplayFailure("expected one approved icon")
        check_icon(case.standalone(), icons[0])


def check_icon(case: IconChecks, icon) -> None:
    summary = icon["summary"]
    if summary["source"] != (case.source.model_dump() if case.source else None):
        raise ReplayFailure("unexpected exported source")
    # All filters must hold. Swapping equivalent checks does not change their meaning.
    activation = (
        cooldowns.Activation.model_validate(summary["activation"])
        if summary["activation"]
        else None
    )
    if activation != case.activation and (
        not activation
        or not case.activation
        or activation.mode != case.activation.mode
        or set(activation.filters) != set(case.activation.filters)
    ):
        raise ReplayFailure("unexpected exported activation")
    expected_summary = case.model_dump(mode="json")["summary"]
    # Existing approved examples used a starter key as their trigger category.
    # Keep the original checks and verify membership in the pinned selection.
    if preset := PACK.templates.get(expected_summary.get("recipe")):
        if preset.families:
            expected_summary.update(recipe="rank", spells=list(preset.families))
        elif preset.spell in PACK.effects:
            expected_summary["recipe"] = "effect"
            names = PACK.effects[preset.spell].names
            name = expected_summary.get("spell")
            expected_summary["effect"] = [name] if name in names else list(names)
        else:
            expected_summary["recipe"] = "spell"
    for key in ("countdown_style", "count_text"):
        if isinstance(expected_summary.get(key), dict):
            expected = expected_summary.pop(key)
            actual = summary.get(key)
            if not actual or any(actual.get(k) != v for k, v in expected.items() if v is not None):
                raise ReplayFailure(f"unexpected exported {key}")
    for key, default in (
        ("inventory_count", None),
        ("load", {}),
        ("display", None),
        ("glow", None),
        ("red_below", None),
    ):
        if summary.get(key) != expected_summary.get(key, default):
            raise ReplayFailure(f"unexpected exported {key}")
    for checks, values in ((expected_summary, summary), (case.properties, icon["properties"])):
        for key, expected in checks.items():
            if (
                key not in values
                or isinstance(expected, bool) != isinstance(values[key], bool)
                or values[key] != expected
            ):
                raise ReplayFailure(f"unexpected exported {key}")


@contextmanager
def isolated_app(agent: inference.Assistant, *, attempts: int = 1):
    """Share one budget across the suite. Keep application telemetry out of evaluations."""
    if isinstance(agent, ConversationScript) and agent.offline_steps:
        scripts = iter([*agent.offline_steps, agent])

        class ScriptedConversation:
            async def respond(self, prompt):
                return await next(scripts).respond(prompt)

        agent = ScriptedConversation()
    env = {
        "AURAGOBLIN_TURN_BURST": str(max(12, attempts)),
        "AURAGOBLIN_CLIENT_BURST": str(max(40, attempts * 6)),
        "AURAGOBLIN_NETWORK_BURST": str(max(80, attempts * 6)),
        traces.ENDPOINT: "",
        "AURAGOBLIN_LANGSMITH_PROJECT": "",
        "AURAGOBLIN_DAILY_USD": "0.06",
        # A discovery or repair on every turn must still fit the ten-run promotion check.
        "AURAGOBLIN_DAILY_TOKENS": str(
            max(130000, attempts * (inference.RESERVE + inference.FOLLOWUP))
        ),
    }
    with (
        TemporaryDirectory() as tmp,
        patch.dict(os.environ, env),
        patch.object(inference, "configured", return_value=agent),
    ):
        path = Path(tmp) / "replay.db"
        with TestClient(create_app(path)) as client:
            yield client, path


def replay(file: Path, *, live: bool = False) -> bool:
    if file.is_symlink() or file.parent.resolve() != CASES:
        raise ValueError("Choose a reviewed case.")
    case = ReviewedCase.model_validate_json(file.read_bytes())
    if case.stage == "draft" and live:
        raise ValueError("Review this draft in LangSmith before live evaluation.")
    agent = inference.configured() if live else case
    if agent is None:
        raise ValueError("Configure the pinned server model for live replay.")
    with isolated_app(agent) as (client, path):
        try:
            check_output(
                case,
                observe(
                    client,
                    case.request,
                    path,
                    case.starter,
                    steps=case.steps,
                    selected_node=case.selected_node,
                ),
            )
        except ReplayFailure as exc:
            print(f"{file.stem} failed ({exc})")
            return False
    print(f"{file.stem} {'live' if live else 'offline'} passed")
    return True


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    cases = {path.stem: path for path in CASES.glob("*.json")}
    parser.add_argument("case", choices=sorted(cases))
    parser.add_argument("--live", action="store_true")
    args = parser.parse_args()
    raise SystemExit(0 if replay(cases[args.case], live=args.live) else 1)
