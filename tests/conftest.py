"""Shared pytest fixtures.

Two responsibilities:

1. Provide an ``http_registry`` fixture that swaps every shared
   ``httpx.Client`` with a ``MockTransport``-backed fake, so tests
   never touch the network. Used by anything that runs HTTP-bound
   code paths (pagination, tools).

2. Provide a ``fake_llm`` fixture for the pipeline tests — a tiny
   stub matching the ``LLMClient`` protocol that returns scripted
   responses. Avoids an LLM provider dependency in CI.
"""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest

# Set safe defaults BEFORE importing any app module — pydantic-settings
# evaluates env vars at class-definition time. Without these, importing
# ``app.config`` in a CI environment without an OpenAI key would still
# work (the fields default to empty strings), but explicit is better.
os.environ.setdefault("OPENAI_API_KEY", "test-key")
os.environ.setdefault("LLM_PROVIDER", "openai")
os.environ.setdefault("LLM_MODEL", "gpt-5.4-nano")
os.environ.setdefault("MOCK_API_BASE_URL", "http://mock.test")


# --- HTTP registry fixture ---------------------------------------------


@dataclass
class RecordedRequest:
    """One HTTP request observed by the MockTransport handler."""

    method: str
    url: str
    headers: dict[str, str]
    content: bytes
    json: Any | None = None


@dataclass
class HttpRegistry:
    """Container exposed to tests for asserting + scripting HTTP."""

    handler: Callable[[httpx.Request], httpx.Response]
    requests: list[RecordedRequest] = field(default_factory=list)


@pytest.fixture
def http_registry(
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[HttpRegistry]:
    """Swap the shared HTTP clients with MockTransport-backed fakes.

    Tests script the upstream's responses by mutating
    ``registry.handler`` (or by stacking handlers on top). Every
    request the app issues is captured into ``registry.requests`` for
    later assertions.
    """
    import json as _json

    from app.http import clients as clients_module

    registry = HttpRegistry(handler=lambda req: httpx.Response(404))

    def _route(req: httpx.Request) -> httpx.Response:
        try:
            parsed = _json.loads(req.content.decode() or "null")
        except (UnicodeDecodeError, _json.JSONDecodeError):
            parsed = None
        registry.requests.append(
            RecordedRequest(
                method=req.method,
                url=str(req.url),
                headers=dict(req.headers),
                content=req.content,
                json=parsed,
            )
        )
        return registry.handler(req)

    transport = httpx.MockTransport(_route)
    fake = httpx.Client(transport=transport, base_url="http://mock.test")

    snapshot = dict(clients_module._clients)
    clients_module._clients.clear()
    clients_module._clients.update(
        {service: fake for service in clients_module.SERVICES}
    )

    try:
        yield registry
    finally:
        fake.close()
        clients_module._clients.clear()
        clients_module._clients.update(snapshot)


# --- Fake LLM ------------------------------------------------------------


@dataclass
class _FakeUsage:
    prompt_tokens: int
    completion_tokens: int


@dataclass
class _FakeMessage:
    content: str


@dataclass
class _FakeResponse:
    message: _FakeMessage
    usage: _FakeUsage


class FakeLLM:
    """Scripted LLM stub matching the call surface of ``LLMClient``.

    ``responses`` is a list of strings (each becomes the next ``chat()``
    return). ``calls`` records the inputs for assertions. Once the
    script is exhausted, further calls raise ``IndexError`` so test
    failures are loud rather than silent.
    """

    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.calls: list[list[Any]] = []

    def chat(
        self,
        messages: list,
        tools: list | None = None,
        **_kwargs: Any,
    ) -> _FakeResponse:
        self.calls.append(messages)
        if not self.responses:
            raise IndexError(
                "FakeLLM script exhausted — production code called "
                "chat() more times than the test scripted."
            )
        body = self.responses.pop(0)
        return _FakeResponse(
            message=_FakeMessage(content=body),
            usage=_FakeUsage(prompt_tokens=10, completion_tokens=5),
        )


@pytest.fixture
def fake_llm() -> Callable[[list[str]], FakeLLM]:
    """Factory for scripted LLM stubs."""
    return lambda responses: FakeLLM(responses)
