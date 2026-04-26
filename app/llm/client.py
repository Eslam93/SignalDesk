"""LLM client abstraction. Both providers conform to the same interface."""

from __future__ import annotations

import json
from typing import Protocol

from anthropic import Anthropic
from openai import OpenAI

from app.config import settings
from app.llm.schemas import ChatResponse, Message, ToolCall, ToolSchema, Usage


class LLMClient(Protocol):
    """Minimal contract the agent loop depends on."""

    def chat(
        self,
        messages: list[Message],
        tools: list[ToolSchema] | None = None,
    ) -> ChatResponse: ...


class OpenAIClient:
    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self._client = OpenAI(api_key=api_key or settings.openai_api_key or None)
        self._model = model or settings.llm_model

    def chat(
        self,
        messages: list[Message],
        tools: list[ToolSchema] | None = None,
    ) -> ChatResponse:
        payload_messages = [_to_openai_message(m) for m in messages]
        payload_tools = [_to_openai_tool(t) for t in tools] if tools else None

        resp = self._client.chat.completions.create(
            model=self._model,
            messages=payload_messages,
            tools=payload_tools,
        )
        choice = resp.choices[0].message

        tool_calls = None
        if choice.tool_calls:
            tool_calls = [
                ToolCall(
                    id=tc.id,
                    name=tc.function.name,
                    arguments=_safe_json_loads(tc.function.arguments),
                )
                for tc in choice.tool_calls
            ]

        return ChatResponse(
            message=Message(
                role="assistant",
                content=choice.content,
                tool_calls=tool_calls,
            ),
            usage=Usage(
                prompt_tokens=resp.usage.prompt_tokens or 0,
                completion_tokens=resp.usage.completion_tokens or 0,
                total_tokens=resp.usage.total_tokens or 0,
            ),
            model=resp.model,
        )


class AnthropicClient:
    def __init__(self, api_key: str | None = None, model: str | None = None) -> None:
        self._client = Anthropic(api_key=api_key or settings.anthropic_api_key or None)
        # Anthropic requires explicit max_tokens; models follow a different naming scheme.
        # If the user configured an OpenAI-style model (e.g. gpt-5.4-nano), fall back to
        # the cheapest Claude that supports tool-use: Haiku 4.5.
        self._model = model or (
            settings.llm_model
            if settings.llm_provider == "anthropic"
            else "claude-haiku-4-5"
        )

    def chat(
        self,
        messages: list[Message],
        tools: list[ToolSchema] | None = None,
    ) -> ChatResponse:
        system_text, convo = _split_system(messages)
        resp = self._client.messages.create(
            model=self._model,
            max_tokens=2048,
            system=system_text or None,
            messages=[_to_anthropic_message(m) for m in convo],
            tools=[_to_anthropic_tool(t) for t in tools] if tools else None,
        )

        content_text_parts: list[str] = []
        tool_calls: list[ToolCall] = []
        for block in resp.content:
            if block.type == "text":
                content_text_parts.append(block.text)
            elif block.type == "tool_use":
                tool_calls.append(
                    ToolCall(
                        id=block.id,
                        name=block.name,
                        arguments=dict(block.input) if block.input else {},
                    )
                )

        return ChatResponse(
            message=Message(
                role="assistant",
                content="\n".join(content_text_parts) if content_text_parts else None,
                tool_calls=tool_calls or None,
            ),
            usage=Usage(
                prompt_tokens=resp.usage.input_tokens,
                completion_tokens=resp.usage.output_tokens,
                total_tokens=resp.usage.input_tokens + resp.usage.output_tokens,
            ),
            model=resp.model,
        )


def build_llm_client() -> LLMClient:
    if settings.llm_provider == "openai":
        return OpenAIClient()
    if settings.llm_provider == "anthropic":
        return AnthropicClient()
    raise ValueError(f"Unknown LLM_PROVIDER: {settings.llm_provider!r}")


# --- OpenAI translation helpers ----------------------------------------------

def _to_openai_message(m: Message) -> dict:
    if m.role == "tool":
        return {
            "role": "tool",
            "tool_call_id": m.tool_call_id,
            "content": m.content or "",
        }
    if m.role == "assistant" and m.tool_calls:
        return {
            "role": "assistant",
            "content": m.content,
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.name,
                        "arguments": json.dumps(tc.arguments),
                    },
                }
                for tc in m.tool_calls
            ],
        }
    return {"role": m.role, "content": m.content or ""}


def _to_openai_tool(t: ToolSchema) -> dict:
    return {
        "type": "function",
        "function": {
            "name": t.name,
            "description": t.description,
            "parameters": t.parameters,
        },
    }


# --- Anthropic translation helpers -------------------------------------------

def _split_system(messages: list[Message]) -> tuple[str, list[Message]]:
    system_parts = [m.content for m in messages if m.role == "system" and m.content]
    convo = [m for m in messages if m.role != "system"]
    return ("\n\n".join(system_parts), convo)


def _to_anthropic_message(m: Message) -> dict:
    if m.role == "user":
        return {"role": "user", "content": m.content or ""}
    if m.role == "tool":
        return {
            "role": "user",
            "content": [
                {
                    "type": "tool_result",
                    "tool_use_id": m.tool_call_id,
                    "content": m.content or "",
                }
            ],
        }
    # assistant
    blocks: list[dict] = []
    if m.content:
        blocks.append({"type": "text", "text": m.content})
    if m.tool_calls:
        for tc in m.tool_calls:
            blocks.append(
                {
                    "type": "tool_use",
                    "id": tc.id,
                    "name": tc.name,
                    "input": tc.arguments,
                }
            )
    return {"role": "assistant", "content": blocks or [{"type": "text", "text": ""}]}


def _to_anthropic_tool(t: ToolSchema) -> dict:
    return {
        "name": t.name,
        "description": t.description,
        "input_schema": t.parameters,
    }


def _safe_json_loads(raw: str | None) -> dict:
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {}
