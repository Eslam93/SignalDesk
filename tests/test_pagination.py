"""Tests for ``app.http.pagination``.

Covers all three cursor styles the upstream services use:

* OData ``@odata.nextLink`` (Microsoft Graph)
* HubSpot ``paging.next.after``
* Atlassian ``startAt`` / ``maxResults`` / ``total``

Each style gets a happy-path multi-page walk plus the "no more pages"
boundary case. The infinite-loop guard is also exercised.
"""

from __future__ import annotations

import json
from collections.abc import Callable

import httpx
import pytest

from app.http.pagination import host_of, iter_items, iter_pages


def _client(handler: Callable[[httpx.Request], httpx.Response]) -> httpx.Client:
    """Build a mock-backed sync client. ``base_url`` is set so relative
    paths in the test inputs resolve as they would in production."""
    return httpx.Client(
        transport=httpx.MockTransport(handler),
        base_url="http://upstream.test",
    )


# --- OData (Microsoft Graph) --------------------------------------------


def test_odata_follows_next_link_across_pages():
    pages = [
        {
            "value": [{"id": "m1"}, {"id": "m2"}],
            "@odata.nextLink": "https://graph.microsoft.test/v1.0/messages?skiptoken=abc",
        },
        {
            "value": [{"id": "m3"}, {"id": "m4"}],
            "@odata.nextLink": "https://graph.microsoft.test/v1.0/messages?skiptoken=def",
        },
        {"value": [{"id": "m5"}]},
    ]
    seen: list[str] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(str(req.url))
        return httpx.Response(200, json=pages.pop(0))

    client = _client(handler)
    items = list(
        iter_items(
            client,
            "/v1.0/messages",
            style="odata",
            items_key="value",
        )
    )
    assert [i["id"] for i in items] == ["m1", "m2", "m3", "m4", "m5"]

    # Page 1 hit the relative path on the configured base host;
    # pages 2+ followed the absolute URLs verbatim.
    assert host_of(seen[0]) == "upstream.test"
    assert host_of(seen[1]) == "graph.microsoft.test"
    assert host_of(seen[2]) == "graph.microsoft.test"


def test_odata_stops_when_no_next_link():
    page = {"value": [{"id": "only"}]}

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=page)

    client = _client(handler)
    items = list(
        iter_items(client, "/v1.0/messages", style="odata", items_key="value")
    )
    assert items == [{"id": "only"}]


# --- HubSpot ------------------------------------------------------------


def test_hubspot_uses_after_cursor_and_preserves_params():
    pages = [
        {
            "results": [{"id": "c1"}],
            "paging": {"next": {"after": "cursor-2"}},
        },
        {
            "results": [{"id": "c2"}],
            "paging": {"next": {"after": "cursor-3"}},
        },
        {"results": [{"id": "c3"}]},
    ]
    seen: list[dict[str, str]] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(dict(req.url.params))
        return httpx.Response(200, json=pages.pop(0))

    client = _client(handler)
    items = list(
        iter_items(
            client,
            "/crm/v3/objects/companies",
            style="hubspot",
            items_key="results",
            params={"limit": "100", "properties": "name"},
        )
    )
    assert [i["id"] for i in items] == ["c1", "c2", "c3"]

    # First request: only the original params.
    assert seen[0] == {"limit": "100", "properties": "name"}
    # Subsequent requests: original params plus the rolling cursor.
    assert seen[1] == {"limit": "100", "properties": "name", "after": "cursor-2"}
    assert seen[2] == {"limit": "100", "properties": "name", "after": "cursor-3"}


def test_hubspot_stops_when_no_next_after():
    pages = [
        {"results": [{"id": "c1"}], "paging": {}},
    ]

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=pages.pop(0))

    client = _client(handler)
    items = list(
        iter_items(
            client,
            "/crm/v3/objects/companies",
            style="hubspot",
            items_key="results",
        )
    )
    assert items == [{"id": "c1"}]


# --- Atlassian (startAt) ------------------------------------------------


def test_atlassian_startat_increments_until_total_consumed():
    pages = [
        {"startAt": 0, "maxResults": 2, "total": 5, "issues": [{"key": "JIRA-1"}, {"key": "JIRA-2"}]},
        {"startAt": 2, "maxResults": 2, "total": 5, "issues": [{"key": "JIRA-3"}, {"key": "JIRA-4"}]},
        {"startAt": 4, "maxResults": 2, "total": 5, "issues": [{"key": "JIRA-5"}]},
    ]
    seen: list[int] = []

    def handler(req: httpx.Request) -> httpx.Response:
        seen.append(int(req.url.params.get("startAt", "0")))
        return httpx.Response(200, json=pages.pop(0))

    client = _client(handler)
    items = list(
        iter_items(
            client,
            "/rest/api/3/search",
            style="atlassian-startat",
            items_key="issues",
            params={"maxResults": "2"},
        )
    )
    assert [i["key"] for i in items] == ["JIRA-1", "JIRA-2", "JIRA-3", "JIRA-4", "JIRA-5"]
    assert seen == [0, 2, 4]


def test_atlassian_startat_stops_on_empty_page_when_total_missing():
    pages = [
        {"startAt": 0, "maxResults": 50, "issues": [{"key": "JIRA-1"}]},
        {"startAt": 50, "maxResults": 50, "issues": []},
    ]

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=pages.pop(0))

    client = _client(handler)
    items = list(
        iter_items(
            client,
            "/rest/api/3/search",
            style="atlassian-startat",
            items_key="issues",
        )
    )
    assert [i["key"] for i in items] == ["JIRA-1"]


# --- Page iterator (raw bodies) -----------------------------------------


def test_iter_pages_yields_raw_responses_for_metadata_access():
    pages = [
        {"startAt": 0, "maxResults": 2, "total": 3, "issues": [{"key": "X"}, {"key": "Y"}]},
        {"startAt": 2, "maxResults": 2, "total": 3, "issues": [{"key": "Z"}]},
    ]

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=pages.pop(0))

    client = _client(handler)
    raw_pages = list(
        iter_pages(
            client,
            "/rest/api/3/search",
            style="atlassian-startat",
            params={"maxResults": "2"},
        )
    )
    # Caller can inspect ``total`` from the first page to size a
    # progress bar, then iterate items via ``iter_items``.
    assert raw_pages[0]["total"] == 3
    assert len(raw_pages) == 2


# --- Infinite-loop guard ------------------------------------------------


def test_iter_pages_raises_when_max_pages_exceeded():
    # An adversarial upstream that keeps handing back a cursor that
    # never advances. The guard rail prevents the iterator from
    # spinning forever.
    page = {
        "value": [{"id": "x"}],
        "@odata.nextLink": "http://upstream.test/v1/x?cursor=stuck",
    }

    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=page)

    client = _client(handler)
    with pytest.raises(RuntimeError, match="exceeded max_pages"):
        list(
            iter_items(
                client,
                "/v1/x",
                style="odata",
                items_key="value",
                max_pages=4,
            )
        )


# --- HTTP error propagation ---------------------------------------------


def test_iter_pages_propagates_http_error():
    def handler(_req: httpx.Request) -> httpx.Response:
        return httpx.Response(500, content=json.dumps({"error": "boom"}).encode())

    client = _client(handler)
    with pytest.raises(httpx.HTTPStatusError):
        list(
            iter_pages(
                client,
                "/v1/x",
                style="odata",
            )
        )
