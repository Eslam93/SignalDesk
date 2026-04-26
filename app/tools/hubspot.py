"""HubSpot CRM tools — company lookup for ARR matching."""

from __future__ import annotations

from app.agent.registry import Tool
from app.llm.schemas import ToolSchema
from app.tools.http_helpers import hubspot_post


def _search_hubspot_company(name: str) -> dict:
    """Full-text search HubSpot companies and return the top matches.

    Returns the `results` list with each company's `id`, `name`, `domain`,
    and `annual_recurring_revenue` among other properties.
    """
    body = {
        "query": name,
        "limit": 5,
        "properties": [
            "name",
            "domain",
            "annual_recurring_revenue",
            "annualrevenue",
            "industry",
            "lifecyclestage",
        ],
    }
    return hubspot_post("/hubspot/crm/v3/objects/companies/search", json=body)


search_hubspot_company_tool = Tool(
    schema=ToolSchema(
        name="search_hubspot_company",
        description=(
            "Find HubSpot company records matching a free-text name query. "
            "Use this to look up a client's Annual Recurring Revenue (ARR) "
            "when you only know their informal name (e.g. 'Acme' -> 'Acme Corp'). "
            "Returns the top 5 matches ranked by text relevance; pick the "
            "most plausible one based on domain and industry context."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {
                    "type": "string",
                    "description": "Company name as referenced in the Teams message.",
                },
            },
            "required": ["name"],
        },
    ),
    func=_search_hubspot_company,
)
