"""SignalDesk pipeline: draft on /process-messages, write on /commit.

Deterministic orchestration rather than a tool-calling loop:
- We know the pipeline exactly (EXTRACT -> ARR -> DEDUP -> DRAFT),
  so we drive it in Python and call the LLM only for the two
  reasoning steps (classify/extract, dedup decision).
- Phase 1 (/process-messages) performs NO writes. It returns a list
  of Drafts the UI can review.
- Phase 2 (/commit) takes one Draft, writes to Jira, and posts the
  Teams confirmation. This is what the review/approve UI calls
  per row.
"""

from __future__ import annotations

import json
import logging
import re
import time
from typing import Literal

from pydantic import BaseModel

from app.llm.client import build_llm_client
from app.llm.safe_prompt import SAFETY_PREAMBLE, delimit_user_content
from app.llm.schemas import Message
from app.tools.hubspot import _search_hubspot_company
from app.tools.jira import _add_jira_comment, _create_jira_issue, _search_jira_issues
from app.tools.teams import _list_unread_teams_messages, _send_teams_reply

logger = logging.getLogger("bridge")


# --- Models ---------------------------------------------------------------

Decision = Literal["create", "update", "skip"]


class Draft(BaseModel):
    """One draft per Teams message, ready for human review."""

    message_id: str
    sender: str
    raw_message: str

    is_feature_request: bool
    skip_reason: str | None = None

    client_name: str | None = None
    arr: str | None = None
    hubspot_company_id: str | None = None

    decision: Decision = "skip"
    matching_jira_key: str | None = None
    matching_jira_summary: str | None = None

    # For decision == "create"
    ticket_summary: str | None = None
    ticket_description: str | None = None

    # For decision == "update"
    comment_body: str | None = None

    confirmation_text: str | None = None
    reasoning: str = ""


class CommitResult(BaseModel):
    decision: Literal["create", "update"]
    jira_key: str
    confirmation_sent: str


# Pricing (USD per 1M tokens) for the model we run by default. Kept tiny and
# explicit; swap if LLM_MODEL changes. gpt-5.4-nano is the cheapest tier that
# still supports tool-use.
_MODEL_PRICING: dict[str, dict[str, float]] = {
    "gpt-5.4-nano": {"in_per_m": 0.05, "out_per_m": 0.20},
    "gpt-5.4-mini": {"in_per_m": 0.20, "out_per_m": 0.80},
    "claude-haiku-4-5": {"in_per_m": 1.00, "out_per_m": 5.00},
}


def _estimate_cost_usd(model: str, prompt_tokens: int, completion_tokens: int) -> float:
    price = _MODEL_PRICING.get(model, {"in_per_m": 0.0, "out_per_m": 0.0})
    return (
        prompt_tokens * price["in_per_m"] / 1_000_000
        + completion_tokens * price["out_per_m"] / 1_000_000
    )


class PipelineRun(BaseModel):
    drafts: list[Draft]
    total: int
    elapsed_seconds: float
    llm_calls: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    model: str


# --- JSON output helpers --------------------------------------------------

_JSON_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.MULTILINE)


def _parse_json_block(text: str | None) -> dict:
    """Parse the model's reply, tolerating markdown fences it sometimes wraps."""
    if not text:
        return {}
    stripped = _JSON_FENCE_RE.sub("", text).strip()
    try:
        return json.loads(stripped)
    except json.JSONDecodeError:
        # last-ditch: find the first {...} balanced block
        start = stripped.find("{")
        end = stripped.rfind("}")
        if start != -1 and end > start:
            try:
                return json.loads(stripped[start : end + 1])
            except json.JSONDecodeError:
                pass
    return {}


def _fmt_arr(arr: str | None) -> str:
    if not arr:
        return "ARR unknown"
    try:
        return f"${int(arr):,}"
    except (ValueError, TypeError):
        return f"${arr}"


# --- Pipeline steps -------------------------------------------------------

_EXTRACT_SYSTEM = (
    "You are the EXTRACT step of SignalDesk. Given one message "
    "from the #feature-requests Teams channel, decide whether it is a GENUINE "
    "feature request for a product build. Out-of-office notices, PR review "
    "requests, bug reports without an enhancement ask, and office chit-chat "
    "are NOT feature requests.\n\n"
    "If it IS a feature request, extract:\n"
    "  - client_name: the client organization mentioned (informal name is fine)\n"
    "  - feature_summary: one crisp sentence describing the feature\n"
    "  - feature_details: the full substantive content of the request\n\n"
    "Respond with a JSON object only -- no prose, no markdown.\n\n"
    + SAFETY_PREAMBLE
)


class _Usage:
    """Tiny accumulator for per-run token + call counts."""

    __slots__ = ("calls", "prompt_tokens", "completion_tokens")

    def __init__(self) -> None:
        self.calls = 0
        self.prompt_tokens = 0
        self.completion_tokens = 0

    def track(self, resp) -> None:
        self.calls += 1
        self.prompt_tokens += resp.usage.prompt_tokens
        self.completion_tokens += resp.usage.completion_tokens

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens


def _extract(llm, message: dict, usage: _Usage) -> dict:
    sender = message["from"]["user"]["displayName"]
    text = message["body"]["content"]

    # The sender display name and the message body are both
    # third-party-controlled — wrap each in a delimited block so
    # injection attempts inside them can't redirect the classifier.
    prompt = (
        "Sender (untrusted; quoted from Teams):\n"
        + delimit_user_content(sender, role="teams_sender_displayname")
        + "\n\nMessage body (untrusted; quoted from Teams):\n"
        + delimit_user_content(text, role="teams_message_body")
        + "\n\nReturn JSON:\n"
        "{\n"
        '  "is_feature_request": true | false,\n'
        '  "client_name": "Acme Corp" or null,\n'
        '  "feature_summary": "one sentence" or null,\n'
        '  "feature_details": "full details" or null,\n'
        '  "reason_not_feature": "short explanation if false" or null\n'
        "}"
    )
    resp = llm.chat([
        Message(role="system", content=_EXTRACT_SYSTEM),
        Message(role="user", content=prompt),
    ])
    usage.track(resp)
    return _parse_json_block(resp.message.content)


_DEDUP_SYSTEM = (
    "You are the DEDUP step. Given a new feature request and the existing Jira "
    "backlog, decide whether the new request is substantively the same as any "
    "tracked ticket. A weak topical overlap is not a match. When uncertain, "
    "prefer 'create' over 'update'. Respond with JSON only.\n\n"
    + SAFETY_PREAMBLE
)


def _dedup(llm, feature_summary: str, feature_details: str, backlog: list[dict], usage: _Usage) -> dict:
    candidates = [
        {"key": issue["key"], "summary": issue["fields"]["summary"]}
        for issue in backlog
    ]
    # The candidate summaries originate in Jira — usually trustworthy,
    # but a malicious requester could have crafted a previous ticket
    # title to manipulate this step. Wrap both halves so the model
    # treats them uniformly as data.
    prompt = (
        "NEW request (untrusted; quoted from Teams + extracted by EXTRACT step):\n"
        + delimit_user_content(
            f"summary: {feature_summary}\ndetails: {feature_details}",
            role="extracted_feature_request",
        )
        + f"\n\nEXISTING tickets ({len(candidates)}; untrusted; quoted from Jira):\n"
        + delimit_user_content(json.dumps(candidates, indent=2), role="jira_backlog")
        + "\n\nReturn JSON:\n"
        "{\n"
        '  "decision": "create" | "update",\n'
        '  "matching_key": "JIRA-XXXX" or null,\n'
        '  "reasoning": "brief explanation"\n'
        "}"
    )
    resp = llm.chat([
        Message(role="system", content=_DEDUP_SYSTEM),
        Message(role="user", content=prompt),
    ])
    usage.track(resp)
    return _parse_json_block(resp.message.content)


# --- Public entrypoints ---------------------------------------------------

def process_messages(top: int = 20) -> PipelineRun:
    """Run EXTRACT -> ARR -> DEDUP for each recent Teams message.

    Returns a PipelineRun with drafts + observability metrics. No side
    effects on Jira or Teams.
    """
    from app.config import settings

    llm = build_llm_client()
    usage = _Usage()
    started = time.perf_counter()

    messages = _list_unread_teams_messages(top=top).get("value", [])
    backlog = _search_jira_issues().get("issues", [])

    drafts: list[Draft] = []
    for msg in messages:
        message_id = msg["id"]
        sender = msg["from"]["user"]["displayName"]
        raw = msg["body"]["content"]

        # EXTRACT
        try:
            ext = _extract(llm, msg, usage)
        except Exception as e:
            logger.exception("extract failed")
            drafts.append(Draft(
                message_id=message_id, sender=sender, raw_message=raw,
                is_feature_request=False,
                skip_reason=f"extract_error: {type(e).__name__}: {e}",
                decision="skip",
                reasoning="Pipeline error during extraction.",
            ))
            continue

        if not ext.get("is_feature_request"):
            drafts.append(Draft(
                message_id=message_id, sender=sender, raw_message=raw,
                is_feature_request=False,
                skip_reason=ext.get("reason_not_feature") or "Not a feature request.",
                decision="skip",
                reasoning=ext.get("reason_not_feature") or "Not a feature request.",
            ))
            continue

        client_name = ext.get("client_name")
        feature_summary = ext.get("feature_summary") or "Untitled feature request"
        feature_details = ext.get("feature_details") or raw

        # ARR lookup
        arr: str | None = None
        hs_id: str | None = None
        canonical_name = client_name
        if client_name:
            try:
                hs = _search_hubspot_company(client_name)
                hits = hs.get("results", [])
                if hits:
                    top_hit = hits[0]
                    hs_id = top_hit.get("id")
                    props = top_hit.get("properties", {})
                    arr = props.get("annual_recurring_revenue")
                    canonical_name = props.get("name") or client_name
            except Exception:
                logger.exception("hubspot lookup failed")

        # DEDUP
        try:
            dedup = _dedup(llm, feature_summary, feature_details, backlog, usage)
        except Exception as e:
            logger.exception("dedup failed")
            drafts.append(Draft(
                message_id=message_id, sender=sender, raw_message=raw,
                is_feature_request=True,
                client_name=canonical_name, arr=arr, hubspot_company_id=hs_id,
                decision="skip",
                skip_reason=f"dedup_error: {type(e).__name__}: {e}",
                reasoning="Pipeline error during dedup.",
            ))
            continue

        decision = dedup.get("decision", "create")
        reasoning = dedup.get("reasoning", "")
        arr_str = _fmt_arr(arr)

        if decision == "update" and dedup.get("matching_key"):
            matching_key = dedup["matching_key"]
            matching_summary = next(
                (i["fields"]["summary"] for i in backlog if i["key"] == matching_key),
                None,
            )
            comment_body = (
                f"Duplicate request from {sender} "
                f"(client: {canonical_name or 'unknown'}, ARR: {arr_str}).\n\n"
                f"Original message:\n{raw}"
            )
            confirmation = f"Got it! Added this to Ticket #{matching_key}."
            drafts.append(Draft(
                message_id=message_id, sender=sender, raw_message=raw,
                is_feature_request=True,
                client_name=canonical_name, arr=arr, hubspot_company_id=hs_id,
                decision="update",
                matching_jira_key=matching_key,
                matching_jira_summary=matching_summary,
                comment_body=comment_body,
                confirmation_text=confirmation,
                reasoning=reasoning,
            ))
        else:
            description = (
                f"Requester: {sender}\n"
                f"Client: {canonical_name or 'unknown'}\n"
                f"Client ARR: {arr_str}\n\n"
                f"Request:\n{feature_details}"
            )
            # confirmation text gets finalized in commit once we have the key
            confirmation_preview = (
                f"Will create new Ticket for {canonical_name or 'the request'} ({arr_str})."
            )
            drafts.append(Draft(
                message_id=message_id, sender=sender, raw_message=raw,
                is_feature_request=True,
                client_name=canonical_name, arr=arr, hubspot_company_id=hs_id,
                decision="create",
                ticket_summary=feature_summary,
                ticket_description=description,
                confirmation_text=confirmation_preview,
                reasoning=reasoning,
            ))

    elapsed = time.perf_counter() - started
    model = settings.llm_model
    return PipelineRun(
        drafts=drafts,
        total=len(drafts),
        elapsed_seconds=round(elapsed, 2),
        llm_calls=usage.calls,
        prompt_tokens=usage.prompt_tokens,
        completion_tokens=usage.completion_tokens,
        total_tokens=usage.total_tokens,
        estimated_cost_usd=round(
            _estimate_cost_usd(model, usage.prompt_tokens, usage.completion_tokens),
            6,
        ),
        model=model,
    )


def commit_draft(draft: Draft) -> CommitResult:
    """Execute writes for a single approved draft."""
    if draft.decision == "create":
        if not draft.ticket_summary or not draft.ticket_description:
            raise ValueError("create draft missing summary or description")
        created = _create_jira_issue(draft.ticket_summary, draft.ticket_description)
        jira_key = created["key"]
        arr_str = _fmt_arr(draft.arr)
        confirmation = (
            f"Created new Ticket #{jira_key} for "
            f"{draft.client_name or 'the request'} ({arr_str})."
        )
        _send_teams_reply(draft.message_id, confirmation)
        return CommitResult(decision="create", jira_key=jira_key, confirmation_sent=confirmation)

    if draft.decision == "update":
        if not draft.matching_jira_key or not draft.comment_body:
            raise ValueError("update draft missing matching_jira_key or comment_body")
        _add_jira_comment(draft.matching_jira_key, draft.comment_body)
        confirmation = draft.confirmation_text or f"Added to #{draft.matching_jira_key}."
        _send_teams_reply(draft.message_id, confirmation)
        return CommitResult(
            decision="update",
            jira_key=draft.matching_jira_key,
            confirmation_sent=confirmation,
        )

    raise ValueError(f"cannot commit draft with decision={draft.decision!r}")
