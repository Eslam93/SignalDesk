"""Microsoft Teams tools — read #feature-requests, reply to requesters."""

from __future__ import annotations

from collections.abc import Iterator
from urllib.parse import quote

from app.agent.registry import Tool
from app.config import settings
from app.http.clients import get_client
from app.http.pagination import iter_items
from app.llm.schemas import ToolSchema
from app.tools.http_helpers import auth_header_for, teams_post


# Page size we ask the upstream for. Microsoft Graph caps this; if we
# request 999 the server may still return 50. The iterator handles that
# transparently — we just keep walking until we have ``top`` items.
_TEAMS_PAGE_SIZE = 50


def _channel_messages_url() -> str:
    tid = settings.teams_team_id
    cid = quote(settings.teams_channel_id, safe="")
    return f"/graph/v1.0/teams/{tid}/channels/{cid}/messages"


def _list_unread_teams_messages(top: int = 20) -> dict:
    """Fetch up to ``top`` recent messages, walking ``@odata.nextLink``.

    Returns the Graph-API shape ``{"value": [...]}`` for backward
    compatibility with the pipeline's existing call sites. The
    important difference vs. the previous implementation is that we
    follow the OData pagination cursor instead of stopping at the first
    page — so a caller asking for ``top=120`` actually receives 120
    messages rather than the upstream's per-page cap.

    Each entry carries ``id``, ``createdDateTime``, ``from.user.displayName``,
    and ``body.content``. Replies to processed messages live under a
    separate endpoint; this only surfaces top-level channel posts.
    """
    items: list[dict] = []
    for msg in _iter_all_unread_teams_messages():
        items.append(msg)
        if len(items) >= top:
            break
    return {"value": items, "@odata.count": len(items)}


def _iter_all_unread_teams_messages() -> Iterator[dict]:
    """Yield channel messages across all pages.

    Use when the caller genuinely needs to process every message in the
    channel (a cleanup job, an analytics dump). The pipeline itself
    bounds its work via :func:`_list_unread_teams_messages`.
    """
    client = get_client("teams")
    headers = auth_header_for("teams")
    yield from iter_items(
        client,
        _channel_messages_url(),
        style="odata",
        items_key="value",
        params={"$top": _TEAMS_PAGE_SIZE},
        headers=headers,
    )


def _send_teams_reply(message_id: str, text: str) -> dict:
    """Post a reply under a specific Teams message.

    Use for the confirmation loop:
      'Got it! Added this to JIRA-123.'
      'Created new JIRA-999 for Acme Corp ($200k ARR).'
    """
    tid = settings.teams_team_id
    cid = quote(settings.teams_channel_id, safe="")
    return teams_post(
        f"/graph/v1.0/teams/{tid}/channels/{cid}/messages/{message_id}/replies",
        json={"body": {"contentType": "text", "content": text}},
    )


list_unread_teams_messages_tool = Tool(
    schema=ToolSchema(
        name="list_unread_teams_messages",
        description=(
            "List the most recent messages in the #feature-requests Teams "
            "channel, newest first. Use this to surface feature requests to "
            "process. Each message has id, from.user.displayName, and "
            "body.content -- the raw text the engineer wrote."
        ),
        parameters={
            "type": "object",
            "properties": {
                "top": {
                    "type": "integer",
                    "description": "How many recent messages to fetch. Default 20.",
                },
            },
            "required": [],
        },
    ),
    func=_list_unread_teams_messages,
)


send_teams_reply_tool = Tool(
    schema=ToolSchema(
        name="send_teams_reply",
        description=(
            "Post a confirmation reply under a specific Teams message. Use "
            "this after a successful create_jira_issue or add_jira_comment "
            "to close the loop with the requester. Text should mention the "
            "Jira key that was created or updated."
        ),
        parameters={
            "type": "object",
            "properties": {
                "message_id": {
                    "type": "string",
                    "description": "Teams message id to reply under (the parent message).",
                },
                "text": {
                    "type": "string",
                    "description": "Confirmation text referencing the Jira key.",
                },
            },
            "required": ["message_id", "text"],
        },
    ),
    func=_send_teams_reply,
)
