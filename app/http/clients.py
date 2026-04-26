"""Lifespan-managed shared HTTP clients (one per upstream service).

Reusing ``httpx.Client`` across requests keeps the connection pool warm — no
new TLS handshake per call. The previous ``with httpx.Client(...)`` per
``_service_request`` opened a fresh pool every call; that's fine against a
local mock and a single user, but production-bound code should pool.

Usage::

    from app.http.clients import get_client
    resp = get_client("jira").get("/rest/api/3/...")

The clients are opened in ``app.main:lifespan`` on startup and closed on
shutdown. Reading ``get_client(...)`` before the lifespan has run raises
``RuntimeError`` so misuse fails loudly rather than silently re-creating a
short-lived pool per call.

Tests should use the ``override_clients`` helper or patch the module-level
``_clients`` dict directly with an ``httpx.Client`` backed by
``httpx.MockTransport`` — see ``tests/conftest.py``.
"""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import httpx

from app.config import settings

# Order matters only for cleanup; the set itself is the source of truth
# for which services we manage clients for.
SERVICES: tuple[str, ...] = ("jira", "hubspot", "teams")

# Module-level registry. Read via ``get_client``; write via ``open_clients``,
# ``close_clients``, or the ``override_clients`` test helper.
_clients: dict[str, httpx.Client] = {}


def _build_client() -> httpx.Client:
    """Construct a fresh httpx.Client with project defaults.

    All three services currently share the same base URL (a local
    docker-compose'd mock on :8080). When pointing at the real Atlassian /
    Graph / HubSpot hosts, you can introduce per-service base URLs by
    branching on the service name here without touching call sites.
    """
    return httpx.Client(
        base_url=settings.mock_api_base_url,
        timeout=settings.mock_api_timeout_seconds,
        # HTTP/2 is available against the real Microsoft Graph and Atlassian
        # Cloud, but enabling it requires the optional ``h2`` extra. Leave
        # off by default so the mock stack works out of the box; flip on
        # via a future setting if the deployment target supports it.
        http2=False,
    )


def open_clients() -> None:
    """Open one ``httpx.Client`` per upstream service.

    Called from FastAPI's ``lifespan`` on startup. Idempotent — re-entry
    is a no-op so test fixtures and reload loops can call it freely.
    """
    for name in SERVICES:
        if name not in _clients:
            _clients[name] = _build_client()


def close_clients() -> None:
    """Close every open client. Called from lifespan on shutdown."""
    while _clients:
        _, client = _clients.popitem()
        client.close()


def get_client(service: str) -> httpx.Client:
    """Return the shared client for a service.

    Raises ``RuntimeError`` if ``open_clients`` has not been called — this
    surfaces lifecycle bugs immediately instead of silently spinning up a
    one-shot pool that would defeat the whole purpose of the registry.
    """
    try:
        return _clients[service]
    except KeyError as exc:
        raise RuntimeError(
            f"HTTP client for {service!r} is not open. "
            "Did the FastAPI lifespan or test fixture forget to call "
            "app.http.clients.open_clients()?"
        ) from exc


@contextmanager
def lifespan_clients() -> Iterator[None]:
    """Open clients on enter, close on exit.

    Used by FastAPI's ``lifespan`` and by integration tests that want the
    real (or MockTransport-backed) registry to be live for the duration
    of a block.
    """
    open_clients()
    try:
        yield
    finally:
        close_clients()


@contextmanager
def override_clients(overrides: dict[str, httpx.Client]) -> Iterator[None]:
    """Temporarily replace clients in the registry (test helper).

    Restores the previous mapping on exit, even if the body raises. The
    overrides typically wrap an ``httpx.MockTransport`` so tests never
    touch the network::

        transport = httpx.MockTransport(handler)
        fake = httpx.Client(transport=transport, base_url="http://mock")
        with override_clients({"jira": fake, "hubspot": fake, "teams": fake}):
            ...
    """
    snapshot = dict(_clients)
    try:
        _clients.update(overrides)
        yield
    finally:
        _clients.clear()
        _clients.update(snapshot)
