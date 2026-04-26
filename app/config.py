"""App configuration loaded from environment / .env."""

from __future__ import annotations

from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

# .env wins over stale/empty shell env vars. Without override=True, a
# parent shell that exported ANTHROPIC_API_KEY="" would keep our real
# key from ever being loaded. This only affects host-mode; docker
# compose passes env_file contents directly.
_env_path = Path(__file__).resolve().parent.parent / ".env"
if _env_path.exists():
    load_dotenv(_env_path, override=True)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # LLM
    openai_api_key: str = Field(default="", description="OpenAI API key")
    anthropic_api_key: str = Field(default="", description="Anthropic API key")
    llm_provider: Literal["openai", "anthropic"] = "openai"
    llm_model: str = "gpt-5.4-nano"

    # Agent
    agent_max_iters: int = 12
    agent_system_prompt: str = (
        "You are SignalDesk. Your job is to turn messy feature-request "
        "messages from the #feature-requests Microsoft Teams channel into structured "
        "Jira tickets (or comments on existing duplicates), while attaching the client's "
        "Annual Recurring Revenue (ARR) from the HubSpot CRM for business-impact context.\n\n"
        "Pipeline per message:\n"
        "1. EXTRACT: Identify the requester (sender displayName), the client organization "
        "they mention, and the core feature request (what they want built).\n"
        "2. ARR: Call search_hubspot_company with the informal client name. Pick the best "
        "match; include ARR in the ticket body.\n"
        "3. DEDUP: Call search_jira_issues and read existing summaries. Decide: does the "
        "request clearly match a tracked ticket, or is it new?\n"
        "4. ACT: If match -> add_jira_comment capturing {requester, client, ARR, new nuance}. "
        "If new -> create_jira_issue with a crisp summary (the feature, not the client) and "
        "a description including requester, client, ARR, and relevant details.\n"
        "5. CONFIRM: send_teams_reply under the original Teams message, referencing the "
        "Jira key, e.g. 'Created JIRA-1234 for Acme Corp ($200k ARR).'\n\n"
        "Rules: Reason step by step BEFORE giving a verdict. Prefer tool calls over guesses. "
        "Do not finalize until every required action is complete."
    )

    # External mock APIs (local docker-compose stack on :8080)
    mock_api_base_url: str = "http://localhost:8080"
    mock_api_timeout_seconds: float = 10.0

    # Per-service auth (generate at /dashboard on the mock)
    jira_email: str = "signaldesk@example.com"
    jira_api_token: str = ""
    hubspot_token: str = ""
    teams_client_secret: str = ""
    teams_team_id: str = "a1b2c3d4-e5f6-7890-abcd-ef0123456789"
    teams_channel_id: str = "19:feature-requests@thread.tacv2"

    # HTTP
    cors_origins: str = "http://localhost:5173"

    # Logging
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @property
    def cors_origins_list(self) -> list[str]:
        return [o.strip() for o in self.cors_origins.split(",") if o.strip()]


settings = Settings()
