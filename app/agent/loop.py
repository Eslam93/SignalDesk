"""The agent loop: send -> tool_calls -> execute -> repeat -> final message."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel

from app.agent.registry import ToolRegistry
from app.llm.client import LLMClient
from app.llm.schemas import Message, ToolCall, Usage

logger = logging.getLogger("agent")

TOOL_RESULT_PREVIEW_LIMIT = 400


class TraceStep(BaseModel):
    step: int
    tool_name: str
    tool_args: dict[str, Any]
    tool_result_preview: str
    tokens_in: int
    tokens_out: int
    error: str | None = None


@dataclass
class AgentResult:
    final_message: str
    trace: list[TraceStep]
    usage: Usage
    iterations: int
    stopped_on: str  # "final_message" | "max_iters"


def run_agent(
    *,
    user_message: str,
    registry: ToolRegistry,
    llm: LLMClient,
    max_iters: int = 10,
    system_prompt: str | None = None,
) -> AgentResult:
    messages: list[Message] = []
    if system_prompt:
        messages.append(Message(role="system", content=system_prompt))
    messages.append(Message(role="user", content=user_message))

    trace: list[TraceStep] = []
    usage_total = Usage()
    tool_schemas = registry.schemas() or None

    for step in range(max_iters):
        resp = llm.chat(messages, tools=tool_schemas)
        usage_total = usage_total + resp.usage
        messages.append(resp.message)

        if not resp.message.tool_calls:
            logger.info(
                json.dumps(
                    {
                        "event": "final_message",
                        "step": step,
                        "tokens_in": resp.usage.prompt_tokens,
                        "tokens_out": resp.usage.completion_tokens,
                    }
                )
            )
            return AgentResult(
                final_message=resp.message.content or "",
                trace=trace,
                usage=usage_total,
                iterations=step + 1,
                stopped_on="final_message",
            )

        for tc in resp.message.tool_calls:
            result_text, error = _execute_tool(registry, tc)
            preview = result_text[:TOOL_RESULT_PREVIEW_LIMIT]
            trace.append(
                TraceStep(
                    step=step,
                    tool_name=tc.name,
                    tool_args=tc.arguments,
                    tool_result_preview=preview,
                    tokens_in=resp.usage.prompt_tokens,
                    tokens_out=resp.usage.completion_tokens,
                    error=error,
                )
            )
            logger.info(
                json.dumps(
                    {
                        "event": "tool_call",
                        "step": step,
                        "tool_name": tc.name,
                        "tool_args": tc.arguments,
                        "tool_result_preview": preview,
                        "tokens_in": resp.usage.prompt_tokens,
                        "tokens_out": resp.usage.completion_tokens,
                        "error": error,
                    }
                )
            )
            messages.append(
                Message(role="tool", tool_call_id=tc.id, content=result_text)
            )

    logger.warning(json.dumps({"event": "max_iters_reached", "iterations": max_iters}))
    last_assistant = next(
        (m.content for m in reversed(messages) if m.role == "assistant" and m.content),
        "",
    )
    return AgentResult(
        final_message=last_assistant
        or f"(Agent stopped after {max_iters} iterations without producing a final answer.)",
        trace=trace,
        usage=usage_total,
        iterations=max_iters,
        stopped_on="max_iters",
    )


def _execute_tool(registry: ToolRegistry, tc: ToolCall) -> tuple[str, str | None]:
    tool = registry.get(tc.name)
    if tool is None:
        msg = f"Unknown tool: {tc.name}"
        return (json.dumps({"error": msg}), msg)

    try:
        result = tool.func(**tc.arguments)
    except Exception as e:  # surface error back to the LLM so it can recover
        msg = f"{type(e).__name__}: {e}"
        return (json.dumps({"error": msg}), msg)

    if isinstance(result, str):
        return (result, None)
    try:
        return (json.dumps(result, default=str), None)
    except TypeError:
        return (str(result), None)
