"""Per-turn Pydantic AI hooks. Only capture model-visible data and typed tool results."""

import json
import logging
import time
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic_ai import RunContext
from pydantic_ai.capabilities import (
    AbstractCapability,
    ValidatedToolArgs,
    WrapModelRequestHandler,
    WrapToolExecuteHandler,
)
from pydantic_ai.messages import ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.tools import ToolDefinition
from pydantic_core import to_json

log = logging.getLogger(__name__)


def _assistant(response: ModelResponse) -> dict[str, Any]:
    return {
        "role": "assistant",
        "content": response.text,
        "tool_calls": [
            {
                "id": call.tool_call_id,
                "type": "function",
                "function": {"name": call.tool_name, "arguments": call.args_as_json_str()},
            }
            for call in response.tool_calls
        ],
    }


def _inputs(request: ModelRequestContext, local: bool) -> dict[str, Any]:
    params = request.model_request_parameters
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": p.content} for p in params.instruction_parts or ()
    ]
    for message in request.messages:
        if isinstance(message, ModelResponse):
            messages.append(_assistant(message))
            continue
        for part in message.parts:
            if isinstance(part, UserPromptPart) and isinstance(part.content, str):
                content = part.content
                if not local:
                    # Public permission covers one turn, including its current display settings.
                    data = json.loads(content)
                    for key in ("previous", "open_request", "applied_choice", "memory"):
                        data.pop(key, None)
                    content = json.dumps(data, ensure_ascii=False)
                messages.append({"role": "user", "content": content})
            elif isinstance(part, ToolReturnPart):
                messages.append(
                    {
                        "role": "tool",
                        "tool_call_id": part.tool_call_id,
                        "content": to_json(part.content).decode(),
                    }
                )
    return {
        "messages": messages,
        "tools": [
            {
                "type": "function",
                "function": {
                    "name": tool.name,
                    "description": tool.description,
                    "parameters": tool.parameters_json_schema,
                },
            }
            for tool in (*params.function_tools, *params.output_tools)
        ],
    }


@dataclass
class Span:
    name: str
    kind: Literal["llm", "tool"]
    started: int = field(default_factory=time.time_ns)
    ended: int = 0
    inputs: dict[str, Any] = field(default_factory=dict[str, Any])
    outputs: dict[str, Any] = field(default_factory=dict[str, Any])
    error: str | None = None


@dataclass
class AgentTrace(AbstractCapability[Any]):
    local: bool
    spans: list[Span] = field(default_factory=list[Span])

    async def wrap_model_request(
        self,
        ctx: RunContext[Any],
        *,
        request_context: ModelRequestContext,
        handler: WrapModelRequestHandler,
    ) -> ModelResponse:
        span = Span(request_context.model.model_name, "llm")
        self.spans.append(span)
        try:
            span.inputs = _inputs(request_context, self.local)
        except Exception as exc:
            log.warning("Model trace input skipped (%s)", type(exc).__name__)
        try:
            response = await handler(request_context)
        except BaseException as exc:
            span.error = type(exc).__name__
            raise
        finally:
            span.ended = time.time_ns()
        try:
            usage = response.usage
            span.outputs = {
                "choices": [{"message": _assistant(response)}],
                "usage_metadata": {
                    "input_tokens": usage.input_tokens,
                    "output_tokens": usage.output_tokens,
                    "total_tokens": usage.input_tokens + usage.output_tokens,
                },
            }
            if usage.cost is not None and "cost" in (response.provider_details or {}):
                span.outputs["usage_metadata"]["total_cost"] = float(usage.cost)
        except Exception as exc:
            log.warning("Model trace output skipped (%s)", type(exc).__name__)
        return response

    async def wrap_tool_execute(
        self,
        ctx: RunContext[Any],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: ValidatedToolArgs,
        handler: WrapToolExecuteHandler,
    ) -> Any:
        span = Span(call.tool_name, "tool", inputs=args)
        self.spans.append(span)
        try:
            result = await handler(args)
            span.outputs = {"result": result}
            return result
        except BaseException as exc:
            span.error = type(exc).__name__
            raise
        finally:
            span.ended = time.time_ns()


# Both validation attempts share a trace. Concurrent requests never share a collector.
current: ContextVar[AgentTrace | None] = ContextVar("agent_trace", default=None)
