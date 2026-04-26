"""Jira Cloud tools — backlog search, ticket creation, commenting.

Every write path here transforms the agent's plain-text content into
Atlassian Document Format **at the tool boundary**. The mock APIs that
ship locally happen to auto-coerce strings into ADF, but the real Jira
Cloud REST v3 rejects plain strings with HTTP 400. Doing the conversion
here means the same code works against the mock and the real service —
no second-system effect, no surprise rejection in production.
"""

from __future__ import annotations

from app.agent.registry import Tool
from app.llm.schemas import ToolSchema
from app.tools.http_helpers import jira_get, jira_post
from app.transforms.adf import text_to_adf


# --- Callables ------------------------------------------------------------

def _search_jira_issues(jql: str = "", max_results: int = 50) -> dict:
    """List the Jira backlog. Mock ignores JQL but returns every issue
    sorted by key, which is all the dedup agent needs. Returns
    {total, issues: [{key, fields: {summary, description, status, ...}}]}.
    """
    params: dict = {"maxResults": max_results}
    if jql:
        params["jql"] = jql
    return jira_get("/jira/rest/api/3/search", params=params)


def _get_jira_issue(issue_key: str) -> dict:
    """Fetch one issue with its full comment thread."""
    return jira_get(f"/jira/rest/api/3/issue/{issue_key}")


def _create_jira_issue(
    summary: str,
    description: str,
    issue_type: str = "Story",
) -> dict:
    """Create a new Story in the JIRA project. Mock returns ``{id, key, self}``.

    ``description`` accepts plain text from the caller; we wrap it in
    an ADF document before sending so the request matches the Jira
    REST v3 contract.
    """
    body = {
        "fields": {
            "summary": summary,
            "description": text_to_adf(description),
            "project": {"key": "JIRA"},
            "issuetype": {"name": issue_type},
        },
    }
    return jira_post("/jira/rest/api/3/issue", json=body)


def _add_jira_comment(issue_key: str, body: str) -> dict:
    """Append a comment to an existing issue.

    ``body`` accepts plain text from the caller; we wrap it in an ADF
    document before sending so the request matches the Jira REST v3
    contract.
    """
    return jira_post(
        f"/jira/rest/api/3/issue/{issue_key}/comment",
        json={"body": text_to_adf(body)},
    )


# --- Tool schemas ---------------------------------------------------------

search_jira_issues_tool = Tool(
    schema=ToolSchema(
        name="search_jira_issues",
        description=(
            "List the Jira backlog to check whether a feature request is already "
            "tracked. Returns {total, issues: [...]} with each issue's key, "
            "summary, and description. Call this BEFORE creating a new ticket "
            "so you can dedup by reading existing summaries."
        ),
        parameters={
            "type": "object",
            "properties": {
                "jql": {
                    "type": "string",
                    "description": "Optional JQL keywords (mock ignores this, kept for API compatibility).",
                },
                "max_results": {
                    "type": "integer",
                    "description": "Max issues per page. Default 50.",
                },
            },
            "required": [],
        },
    ),
    func=_search_jira_issues,
)

get_jira_issue_tool = Tool(
    schema=ToolSchema(
        name="get_jira_issue",
        description=(
            "Fetch one Jira issue in full, including all comments. Use to read "
            "deeper context (existing comments, full description) before "
            "deciding whether to comment or create new."
        ),
        parameters={
            "type": "object",
            "properties": {
                "issue_key": {
                    "type": "string",
                    "description": "Jira key, e.g. 'JIRA-1200'.",
                },
            },
            "required": ["issue_key"],
        },
    ),
    func=_get_jira_issue,
)

create_jira_issue_tool = Tool(
    schema=ToolSchema(
        name="create_jira_issue",
        description=(
            "Create a new Jira Story when no existing issue matches. Put the "
            "client name and ARR in the description so downstream triage has "
            "the business context. Returns {id, key, self}."
        ),
        parameters={
            "type": "object",
            "properties": {
                "summary": {
                    "type": "string",
                    "description": "One-sentence title. Capture the requested feature, not the client name.",
                },
                "description": {
                    "type": "string",
                    "description": "Full body: requester, client, client ARR, and details of the ask.",
                },
                "issue_type": {
                    "type": "string",
                    "description": "'Story' | 'Bug' | 'Task'. Default 'Story'.",
                },
            },
            "required": ["summary", "description"],
        },
    ),
    func=_create_jira_issue,
)

add_jira_comment_tool = Tool(
    schema=ToolSchema(
        name="add_jira_comment",
        description=(
            "Add a comment to an existing Jira issue when the request is a "
            "duplicate of one already tracked. Include the new requester, "
            "client, ARR, and any added nuance from their message."
        ),
        parameters={
            "type": "object",
            "properties": {
                "issue_key": {
                    "type": "string",
                    "description": "Jira key to comment on, e.g. 'JIRA-1200'.",
                },
                "body": {
                    "type": "string",
                    "description": "Plain-text comment body.",
                },
            },
            "required": ["issue_key", "body"],
        },
    ),
    func=_add_jira_comment,
)
