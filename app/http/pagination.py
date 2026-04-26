"""Pagination iterators for the three cursor styles we encounter.

The mock APIs only ever return one page during local runs, but the real
services pageinate aggressively. Code that calls the upstream APIs should
**always** use these iterators rather than asking for a single page and
hoping for the best — that was one of the call-outs in the post-mortem.

Three styles are supported:

* ``"odata"`` — Microsoft Graph and other OData v4 endpoints. The next
  page is identified by a fully qualified ``@odata.nextLink`` URL in the
  response body. Items live under ``value``.

* ``"hubspot"`` — HubSpot CRM v3 and v4 search/list endpoints. The next
  page cursor is at ``paging.next.after``; the client passes it back as
  ``?after=<token>`` to the same URL. Items live under ``results``.

* ``"atlassian-startat"`` — Jira Cloud REST v2/v3 ``/search``,
  ``/issue/{key}/comment``, and similar legacy endpoints. The response
  has ``startAt``, ``maxResults``, and ``total``; the next page is
  requested with ``startAt = previous startAt + previous page size``.

Both raw page-level (:func:`iter_pages`) and flattened item-level
(:func:`iter_items`) iterators are exposed. The latter is what most
callers want; the former is useful when you need page metadata (e.g.
``total`` from Atlassian to size a progress bar).
"""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any, Literal
from urllib.parse import urlsplit

import httpx

PaginationStyle = Literal["odata", "hubspot", "atlassian-startat"]


# Loose upper bound. We never expect to exhaust this; it exists so a
# misconfigured cursor can't accidentally turn into an infinite loop.
_DEFAULT_MAX_PAGES = 1_000


def iter_pages(
    client: httpx.Client,
    url: str,
    *,
    style: PaginationStyle,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    max_pages: int | None = None,
) -> Iterator[dict]:
    """Yield response bodies one page at a time, following the cursor.

    Stops when the upstream signals "no more pages" via the style's
    natural sentinel (no ``@odata.nextLink``, no ``paging.next.after``,
    or ``startAt + len(items) >= total``).
    """
    cap = max_pages if max_pages is not None else _DEFAULT_MAX_PAGES
    request_params: dict[str, Any] = dict(params or {})
    request_url: str = url

    for _ in range(cap):
        resp = client.get(request_url, params=request_params, headers=headers)
        resp.raise_for_status()
        page = resp.json()
        yield page

        next_url, next_params = _next_cursor(page, style, request_params)
        if next_url is _STOP:
            return
        if next_url is _SAME_URL:
            # Same endpoint, fresh params (HubSpot/Atlassian cursor pattern).
            request_params = next_params
        else:
            # Absolute URL handed back by the upstream (OData @odata.nextLink).
            request_url = next_url
            request_params = next_params

    raise RuntimeError(
        f"iter_pages exceeded max_pages={cap} for url={url!r}; "
        "either the upstream returned a self-referential cursor or the "
        "page count is genuinely larger than the cap."
    )


def iter_items(
    client: httpx.Client,
    url: str,
    *,
    style: PaginationStyle,
    items_key: str,
    params: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    max_pages: int | None = None,
) -> Iterator[dict]:
    """Yield individual items across all pages.

    ``items_key`` is the field on each page that carries the list of
    items — ``"value"`` for OData, ``"results"`` for HubSpot,
    ``"issues"`` (or whatever) for Atlassian. The caller knows their
    endpoint; we don't try to guess.
    """
    for page in iter_pages(
        client,
        url,
        style=style,
        params=params,
        headers=headers,
        max_pages=max_pages,
    ):
        items = page.get(items_key) or []
        yield from items


# --- Style adapters -------------------------------------------------------

# Sentinels for the cursor result. ``_STOP`` ends iteration; ``_SAME_URL``
# means "request the same URL again with these new params" (HubSpot and
# Atlassian both work this way). For OData, the adapter returns an
# absolute URL because @odata.nextLink is fully qualified.
_STOP: object = object()
_SAME_URL: object = object()


def _next_cursor(
    page: dict,
    style: PaginationStyle,
    current_params: dict[str, Any],
) -> tuple[Any, dict[str, Any]]:
    if style == "odata":
        return _next_odata(page)
    if style == "hubspot":
        return _next_hubspot(page, current_params)
    if style == "atlassian-startat":
        return _next_atlassian_startat(page, current_params)
    raise ValueError(f"unknown pagination style: {style!r}")


def _next_odata(page: dict) -> tuple[Any, dict[str, Any]]:
    next_link = page.get("@odata.nextLink")
    if not next_link:
        return _STOP, {}
    # ``@odata.nextLink`` is a complete URL with the cursor already
    # encoded in the query string. We pass it as the URL with no extra
    # params so we don't double-append; httpx accepts an absolute URL
    # even when ``base_url`` is configured on the client.
    return next_link, {}


def _next_hubspot(
    page: dict, current_params: dict[str, Any]
) -> tuple[Any, dict[str, Any]]:
    paging = page.get("paging") or {}
    next_block = paging.get("next") or {}
    after = next_block.get("after")
    if not after:
        return _STOP, {}
    # Preserve any other query params (limit, properties, sort, etc.)
    # and layer the cursor on top.
    next_params = dict(current_params)
    next_params["after"] = after
    return _SAME_URL, next_params


def _next_atlassian_startat(
    page: dict, current_params: dict[str, Any]
) -> tuple[Any, dict[str, Any]]:
    start_at = int(page.get("startAt", 0))
    # ``maxResults`` in the response is what the server actually
    # honoured, which can be smaller than what we asked for.
    page_size = int(page.get("maxResults", 0))
    total = page.get("total")

    if total is None:
        # Some Atlassian endpoints omit ``total`` and expect the client
        # to keep paging until an empty page comes back. Fall back to
        # an empty-page-stop heuristic.
        items_count = sum(
            len(v) for v in page.values() if isinstance(v, list)
        )
        if items_count == 0:
            return _STOP, {}
    elif start_at + page_size >= int(total):
        return _STOP, {}

    next_params = dict(current_params)
    next_params["startAt"] = start_at + page_size
    return _SAME_URL, next_params


def host_of(url: str) -> str:
    """Return the host portion of a URL.

    Used by tests asserting that OData ``@odata.nextLink`` URLs were
    followed verbatim and not mangled through ``base_url`` resolution.
    """
    return urlsplit(url).netloc
