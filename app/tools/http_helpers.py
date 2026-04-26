"""Per-service HTTP wrappers around the upstream mock APIs.

Three services, three auth schemes:

* **Jira** — HTTP Basic, ``base64(email:token)``
* **HubSpot** — Bearer token (private-app access token)
* **Teams** — OAuth 2.0 ``client_credentials`` -> ``access_token``
  (cached in-process with a 60s refresh margin)

The actual HTTP work runs through the shared, lifespan-managed
``httpx.Client`` registry in :mod:`app.http.clients`. Each call reuses
the connection pool — no per-request TLS handshake, no per-request
client construction.

Exposes six convenience functions: ``{jira,hubspot,teams}_{get,post}``.
Each retries on 5xx / transport errors only (4xx surfaces immediately so
the agent can reason about a bad request rather than retrying it).
"""

from __future__ import annotations

import base64
import json
import logging
import time
from typing import Any

import httpx
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from app.config import settings
from app.http.clients import get_client

logger = logging.getLogger("tools.http")


def _is_retryable(exc: BaseException) -> bool:
    if isinstance(exc, httpx.TransportError):
        return True
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code >= 500
    return False


# --- Auth header builders -------------------------------------------------


def _jira_auth_header() -> dict[str, str]:
    creds = base64.b64encode(
        f"{settings.jira_email}:{settings.jira_api_token}".encode()
    ).decode()
    return {"Authorization": f"Basic {creds}"}


def _hubspot_auth_header() -> dict[str, str]:
    return {"Authorization": f"Bearer {settings.hubspot_token}"}


# Teams OAuth token cache (client_credentials -> access_token, expires_in=3600).
_teams_cache: dict[str, Any] = {"token": None, "expires_at": 0.0}


def _fetch_teams_access_token() -> tuple[str, int]:
    """Exchange the client_credentials grant for an access token.

    Reuses the shared ``teams`` client so the OAuth round-trip benefits
    from the same connection pool the subsequent authenticated calls
    use. Auth endpoints are typically the cheapest pool to skip the
    handshake on.
    """
    client = get_client("teams")
    resp = client.post(
        "/auth/teams/token",
        data={
            "grant_type": "client_credentials",
            "client_id": "signaldesk",
            "client_secret": settings.teams_client_secret,
            "scope": "https://graph.microsoft.com/.default",
        },
    )
    resp.raise_for_status()
    payload = resp.json()
    return payload["access_token"], int(payload.get("expires_in", 3600))


def _teams_auth_header() -> dict[str, str]:
    now = time.time()
    if _teams_cache["token"] and now < _teams_cache["expires_at"] - 60:
        return {"Authorization": f"Bearer {_teams_cache['token']}"}
    access_token, expires_in = _fetch_teams_access_token()
    _teams_cache["token"] = access_token
    _teams_cache["expires_at"] = now + expires_in
    return {"Authorization": f"Bearer {access_token}"}


_AUTH_HEADER_FOR = {
    "jira": _jira_auth_header,
    "hubspot": _hubspot_auth_header,
    "teams": _teams_auth_header,
}


def auth_header_for(service: str) -> dict[str, str]:
    """Return a fresh auth header dict for the named service.

    Public helper used by tools that need to call the upstream directly
    (e.g. the pagination iterator) without going through the
    ``_service_request`` wrapper. Token caching for Teams happens
    inside the underlying builder so callers don't need to think about it.
    """
    try:
        return _AUTH_HEADER_FOR[service]()
    except KeyError as exc:
        raise ValueError(f"unknown service: {service!r}") from exc


# --- Core request ---------------------------------------------------------


@retry(
    reraise=True,
    stop=stop_after_attempt(3),
    wait=wait_exponential(multiplier=0.3, min=0.3, max=2.0),
    retry=retry_if_exception(_is_retryable),
)
def _service_request(service: str, method: str, path: str, **kwargs: Any) -> dict:
    headers = kwargs.pop("headers", {}) or {}
    headers.update(_AUTH_HEADER_FOR[service]())

    client = get_client(service)
    resp = client.request(method, path, headers=headers, **kwargs)
    logger.info(
        json.dumps(
            {
                "event": "mock_api_request",
                "service": service,
                "method": method,
                "url": path,
                "status": resp.status_code,
            }
        )
    )
    resp.raise_for_status()
    if resp.headers.get("content-type", "").startswith("application/json"):
        return resp.json()
    return {"text": resp.text}


# --- Public per-service helpers ------------------------------------------


def jira_get(path: str, **kwargs: Any) -> dict:
    return _service_request("jira", "GET", path, **kwargs)


def jira_post(path: str, **kwargs: Any) -> dict:
    return _service_request("jira", "POST", path, **kwargs)


def hubspot_get(path: str, **kwargs: Any) -> dict:
    return _service_request("hubspot", "GET", path, **kwargs)


def hubspot_post(path: str, **kwargs: Any) -> dict:
    return _service_request("hubspot", "POST", path, **kwargs)


def teams_get(path: str, **kwargs: Any) -> dict:
    return _service_request("teams", "GET", path, **kwargs)


def teams_post(path: str, **kwargs: Any) -> dict:
    return _service_request("teams", "POST", path, **kwargs)
