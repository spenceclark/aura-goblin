"""Validate an assisted turn on a detached draft, with one shared follow-up allowance."""

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from functools import cache
from typing import Any, cast

from pydantic import ValidationError
from pydantic_ai.exceptions import OutputRetriesExceeded
from pydantic_ai.messages import ModelResponse

from . import inference as ai
from .serialization import AuraError
from .validation import DesignError, UnsupportedBehaviour
from .workspace import Message, Workspace


class Outdated(AuraError):
    """The model answered for a different revision."""


@cache
def _known_fields() -> frozenset[str]:
    schema = ai.Response.model_json_schema()
    return frozenset(
        key for definition in schema["$defs"].values() for key in definition.get("properties", {})
    )


def _feedback(error: OutputRetriesExceeded) -> str | None:
    """Only return schema-defined field names and validator codes, never input or messages."""
    cause = error.__cause__
    if error.last_cause != "validation_error" or not isinstance(cause, ValidationError):
        return None
    issues: list[str] = []
    for item in cause.errors(include_input=False, include_context=False, include_url=False):
        # Unknown writes, unrecognised structures and revision errors are terminal.
        if item["type"] not in {
            "missing",
            "greater_than",
            "greater_than_equal",
            "less_than",
            "less_than_equal",
            "literal_error",
            "int_type",
            "bool_type",
            "float_type",
            "string_too_long",
            "string_too_short",
            "value_error",
            "too_short",
            "too_long",
        }:
            return None
        path = [k for k in item["loc"] if isinstance(k, str) and k in _known_fields()]
        if not path or "base_revision" in path or "target" in path:
            return None
        if "native" in path or "load" in path:
            # These maps can contain arbitrary keys. Fail closed on unrecognised writes.
            return None
        issues.append(".".join(path[-3:]) + " " + item["type"])
    return ", ".join(issues[:3]) if issues else None


def _raw_reply(error: OutputRetriesExceeded) -> dict[str, Any] | None:
    if not error.conversation:
        return None
    responses = [m for m in error.conversation.messages if isinstance(m, ModelResponse)]
    if len(responses) != 1 or len(responses[0].tool_calls) != 1:
        return None
    reply = responses[0].tool_calls[0].args_as_dict().get("result")
    return cast(dict[str, Any], reply) if isinstance(reply, dict) else None


def _scope(reply: dict[str, Any]) -> tuple[object, object]:
    design = reply.get("design")
    if reply.get("kind") != "propose" or not isinstance(design, dict):
        return None, None
    fields = cast(dict[str, Any], design)
    if fields.get("type") == "revise":
        edits: list[object] = fields.get("edits", [])
        if not isinstance(fields.get("edits"), list):
            return "revise", None
        return "revise", (
            tuple(cast(dict[str, object], e).get("target") for e in edits if isinstance(e, dict)),
            len(fields["add"]) if isinstance(fields.get("add"), list) else 0,
        )
    return fields.get("type"), fields.get("target")


def _rejected(error: OutputRetriesExceeded) -> ai.Rejected | None:
    if not error.conversation:
        return None
    replies = [m for m in error.conversation.messages if isinstance(m, ModelResponse)]
    if not replies:
        return None
    tokens = sum(r.usage.input_tokens + r.usage.output_tokens for r in replies)
    return ai.Rejected(tokens, ai.reported_cost(replies), len(replies))


def _combine(first: ai.Billable, last: ai.Billable) -> ai.Billable:
    cost = None
    if first.cost is not None and last.cost is not None and first.tokens > 0 and last.tokens > 0:
        cost = first.cost + last.cost
    return replace(
        last, tokens=first.tokens + last.tokens, cost=cost, requests=first.requests + last.requests
    )


@dataclass
class Attempt:
    usage: ai.Billable | None = None
    repaired: bool = False

    async def run(
        self,
        assistant: ai.Assistant,
        state: Workspace,
        prompt: str,
        can_continue: Callable[[], Awaitable[bool]],
    ) -> Workspace:
        data = json.loads(prompt)
        current = prompt
        scope = None
        for attempt in range(2):
            previous, self.usage = self.usage, None  # Keep the reservation on interruption.
            try:
                result = await assistant.respond(current)
                self.usage = result
                reply = result.reply
                if isinstance(reply, ai.Propose):
                    if reply.base_revision != state.revision:
                        raise Outdated("DeepSeek returned an outdated proposal. Retry.")
                    if scope is not None and _scope(reply.model_dump()) != scope:
                        raise AuraError(
                            "The correction changed the requested scope. Please clarify."
                        )
                trial = state.model_copy(deep=True)
                trial.messages.append(Message(role="user", text=data["request"]))
                try:
                    ai.handle_reply(trial, current, reply, result.hits)
                except UnsupportedBehaviour as exc:
                    # A change of behaviour needs the player, never an automatic retry.
                    # Record the clarification the player saw. The provider's original
                    # tool call stays in its child span when full tracing is enabled.
                    gap = ai.ask_about_gap(str(exc))
                    self.usage = replace(result, reply=gap)
                    ai.handle_reply(trial, current, gap, result.hits)
                return trial
            except (OutputRetriesExceeded, DesignError) as exc:
                if isinstance(exc, OutputRetriesExceeded):
                    self.usage = _rejected(exc)
                    issue = _feedback(exc)
                    raw = _raw_reply(exc)
                    if (
                        not issue
                        or not raw
                        or (
                            raw.get("kind") == "propose"
                            and raw.get("base_revision") != state.revision
                        )
                    ):
                        raise
                    scope = _scope(raw)
                else:
                    if not isinstance(self.usage, ai.Result):
                        raise
                    scope = _scope(self.usage.reply.model_dump())
                    issue = str(exc)
                reserve = ai.lookup_reservation.get()
                if (
                    attempt
                    or not self.usage
                    or self.usage.requests != 1
                    or not callable(reserve)
                    or not await can_continue()
                    or not reserve()
                ):
                    raise
                action, target = scope
                correction: dict[str, object] = {
                    "issue": issue,
                    "retry": "Fix your rejected output to match the player's original request. Ask before any compromise.",
                }
                # Only a parsed proposal that reached a known design constraint
                # can supply data here. Never echo invalid tool input or chat text.
                if isinstance(self.usage, ai.Result) and isinstance(self.usage.reply, ai.Propose):
                    design = self.usage.reply.design.model_dump(
                        mode="json", exclude_none=True, exclude_unset=True
                    )
                    if len(json.dumps(design).encode()) <= 1024:
                        correction["rejected_model_design"] = design
                if isinstance(action, str) and action in data["capabilities"]["designs"]:
                    correction["action"] = action
                if isinstance(target, str) and (
                    target == data["selected_node"]
                    or any(member["id"] == target for member in data.get("group", []))
                ):
                    correction["target"] = target
                # An alternative that needs agreement gets its own fresh turn.
                # A repair cannot pre-authorize a substitute through answer buttons.
                data["capabilities"]["choices"] = False
                current = json.dumps(
                    {"validation": correction} | data,
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                self.repaired = True
                ai.lookup_reservation.set(False)
            finally:
                if previous and self.usage:
                    self.usage = _combine(previous, self.usage)
        raise AssertionError("unreachable")
