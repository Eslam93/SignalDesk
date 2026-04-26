"""SignalDesk tools.

Seven callables across three services, registered in a canonical order
that roughly matches the pipeline the agent has to run:

  READ   list_unread_teams_messages   -> which requests exist
  READ   search_hubspot_company        -> ARR lookup per client
  READ   search_jira_issues            -> dedup check
  READ   get_jira_issue                -> deeper context when needed
  WRITE  create_jira_issue             -> new ticket
  WRITE  add_jira_comment              -> update existing ticket
  WRITE  send_teams_reply              -> close the loop

Tool bodies live in hubspot.py / jira.py / teams.py. This module only
registers and exports them.
"""

from __future__ import annotations

from app.agent.registry import ToolRegistry
from app.tools.hubspot import search_hubspot_company_tool
from app.tools.jira import (
    add_jira_comment_tool,
    create_jira_issue_tool,
    get_jira_issue_tool,
    search_jira_issues_tool,
)
from app.tools.teams import (
    list_unread_teams_messages_tool,
    send_teams_reply_tool,
)

__all__ = [
    "add_jira_comment_tool",
    "create_jira_issue_tool",
    "default_registry",
    "get_jira_issue_tool",
    "list_unread_teams_messages_tool",
    "search_hubspot_company_tool",
    "search_jira_issues_tool",
    "send_teams_reply_tool",
]


def default_registry() -> ToolRegistry:
    return ToolRegistry(
        [
            list_unread_teams_messages_tool,
            search_hubspot_company_tool,
            search_jira_issues_tool,
            get_jira_issue_tool,
            create_jira_issue_tool,
            add_jira_comment_tool,
            send_teams_reply_tool,
        ]
    )
