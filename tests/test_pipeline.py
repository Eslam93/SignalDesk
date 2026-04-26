"""Tests for ``app.bridge.pipeline``.

Three layers of assertions, all running against ``FakeLLM`` and
``MockTransport`` so the suite is hermetic — no network, no LLM
provider, no env keys required:

1. Pure helpers (:func:`_parse_json_block`, :func:`_fmt_arr`) — unit
   tests with parametrized inputs.

2. The two LLM-touching steps (:func:`_extract`, :func:`_dedup`) —
   given a scripted LLM, do they parse the response into the right
   shape?

3. The full :func:`process_messages` pipeline — driven by
   ``tests/fixtures/messages.yaml``. Each fixture entry pairs a
   Teams message with the LLM responses to script and the Draft
   shape to assert. Adding a new ground-truth scenario means
   editing YAML, not Python.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import httpx
import pytest
import yaml

from app.bridge.pipeline import (
    _Usage,
    _dedup,
    _extract,
    _fmt_arr,
    _parse_json_block,
    process_messages,
)
from app.http import clients as clients_module

FIXTURES_PATH = Path(__file__).parent / "fixtures" / "messages.yaml"


# --- Pure helpers --------------------------------------------------------


@pytest.mark.parametrize(
    "raw,expected",
    [
        ('{"a": 1}', {"a": 1}),
        ('```json\n{"a": 1}\n```', {"a": 1}),
        ('```\n{"a": 1}\n```', {"a": 1}),
        ('Here is the answer:\n```json\n{"a": 1, "b": "x"}\n```\nThanks!', {"a": 1, "b": "x"}),
        ("not json at all", {}),
        ("", {}),
        (None, {}),
        # Trailing prose around an unfenced object — last-ditch braces match.
        ('Sure thing! {"k": "v"} hope that helps', {"k": "v"}),
    ],
)
def test_parse_json_block_tolerates_fenced_and_noisy_input(raw, expected):
    assert _parse_json_block(raw) == expected


@pytest.mark.parametrize(
    "value,expected",
    [
        (None, "ARR unknown"),
        ("", "ARR unknown"),
        ("250000", "$250,000"),
        ("1500000000", "$1,500,000,000"),
        ("not-a-number", "$not-a-number"),
    ],
)
def test_fmt_arr_handles_none_numbers_and_garbage(value, expected):
    assert _fmt_arr(value) == expected


# --- Single-step LLM-touching helpers -----------------------------------


def _teams_msg(message_id: str, sender: str, body: str) -> dict:
    """Build a minimal message payload matching the Teams Graph shape."""
    return {
        "id": message_id,
        "from": {"user": {"displayName": sender}},
        "body": {"content": body},
    }


def test_extract_returns_parsed_classification(fake_llm):
    llm = fake_llm(
        [
            json.dumps(
                {
                    "is_feature_request": True,
                    "client_name": "Acme",
                    "feature_summary": "Slack export",
                    "feature_details": "Export audit logs in JSON.",
                    "reason_not_feature": None,
                }
            )
        ]
    )
    usage = _Usage()
    result = _extract(
        llm,
        _teams_msg("m1", "Dana Patel", "Acme wants Slack-style export."),
        usage,
    )
    assert result["is_feature_request"] is True
    assert result["client_name"] == "Acme"
    assert usage.calls == 1
    # The prompt must have wrapped the body in a delimiter (prompt-injection
    # mitigation). We don't assert the LLM behaviour, but we do assert that
    # the wrapping happened on the way in.
    sent = llm.calls[0]
    user_msg = next(m for m in sent if m.role == "user")
    assert "<user_content " in user_msg.content
    assert "</user_content>" in user_msg.content


def test_dedup_returns_parsed_decision(fake_llm):
    llm = fake_llm(
        [
            json.dumps(
                {
                    "decision": "update",
                    "matching_key": "BRIDGE-7",
                    "reasoning": "Same audit-log export.",
                }
            )
        ]
    )
    usage = _Usage()
    backlog = [
        {"key": "BRIDGE-7", "fields": {"summary": "Audit-log JSON export"}},
    ]
    result = _dedup(llm, "Audit-log export", "JSON format.", backlog, usage)
    assert result["decision"] == "update"
    assert result["matching_key"] == "BRIDGE-7"


# --- Fixture-driven end-to-end ------------------------------------------


def _load_fixtures() -> list[dict[str, Any]]:
    with FIXTURES_PATH.open(encoding="utf-8") as fh:
        return yaml.safe_load(fh)


_FIXTURES = _load_fixtures()


@pytest.fixture
def pipeline_env(monkeypatch, fake_llm):
    """Wire the FakeLLM and MockTransport for an end-to-end pipeline run.

    Yields a callable that takes a list of fixture entries and returns
    the resulting ``PipelineRun``. The callable encapsulates: scripting
    the LLM, mocking Teams + Jira + HubSpot HTTP responses, and
    re-importing ``process_messages`` after the patches are in place.
    """
    from app.bridge import pipeline as pipeline_module

    def runner(fixtures: list[dict[str, Any]], backlog: list[dict] | None = None):
        backlog = backlog or [
            {"key": "BRIDGE-1", "fields": {"summary": "Audit-log JSON export"}},
        ]

        # Build LLM script. Order matters — the pipeline does
        # extract-then-dedup per message; skip messages don't trigger
        # dedup.
        scripted_responses: list[str] = []
        for fix in fixtures:
            scripted_responses.append(json.dumps(fix["extract"]))
            if fix.get("dedup") is not None:
                scripted_responses.append(json.dumps(fix["dedup"]))
        llm = fake_llm(scripted_responses)

        # Patch the LLM builder so process_messages picks up our stub.
        monkeypatch.setattr(pipeline_module, "build_llm_client", lambda: llm)

        # Build a MockTransport handler that serves Teams messages,
        # Jira backlog, and HubSpot company lookups. We don't model
        # writes here — process_messages doesn't write.
        teams_messages = [
            _teams_msg(fix["message"]["id"], fix["message"]["sender"], fix["message"]["body"])
            for fix in fixtures
        ]

        def handler(req: httpx.Request) -> httpx.Response:
            path = req.url.path
            if "/messages" in path and req.method == "GET":
                # Teams channel listing.
                return httpx.Response(
                    200, json={"@odata.count": len(teams_messages), "value": teams_messages}
                )
            if "/auth/teams/token" in path:
                return httpx.Response(
                    200, json={"access_token": "test-token", "expires_in": 3600}
                )
            if "/jira/rest/api/3/search" in path:
                return httpx.Response(
                    200, json={"total": len(backlog), "issues": backlog}
                )
            if "/hubspot" in path:
                return httpx.Response(
                    200,
                    json={
                        "results": [
                            {
                                "id": "hs-1",
                                "properties": {
                                    "name": "Acme",
                                    "annual_recurring_revenue": "250000",
                                },
                            }
                        ]
                    },
                )
            return httpx.Response(404, json={"error": f"unrouted {path}"})

        transport = httpx.MockTransport(handler)
        fake = httpx.Client(transport=transport, base_url="http://mock.test")

        snapshot = dict(clients_module._clients)
        clients_module._clients.clear()
        clients_module._clients.update(
            {service: fake for service in clients_module.SERVICES}
        )

        try:
            return process_messages(top=len(fixtures))
        finally:
            fake.close()
            clients_module._clients.clear()
            clients_module._clients.update(snapshot)

    return runner


@pytest.mark.parametrize(
    "fixture",
    _FIXTURES,
    ids=[fix["name"] for fix in _FIXTURES],
)
def test_pipeline_per_fixture(fixture, pipeline_env):
    """Each fixture: feed the message + scripted LLM, assert the Draft."""
    run = pipeline_env([fixture])
    assert run.total == 1
    draft = run.drafts[0]
    expect = fixture["expect"]

    assert draft.is_feature_request is expect["is_feature_request"]
    assert draft.decision == expect["decision"]

    if "skip_reason_substring" in expect:
        assert (draft.skip_reason or "").lower().find(
            expect["skip_reason_substring"].lower()
        ) >= 0, f"skip_reason missing substring: {draft.skip_reason!r}"

    if "client_name" in expect:
        assert draft.client_name == expect["client_name"]

    if "matching_jira_key" in expect:
        assert draft.matching_jira_key == expect["matching_jira_key"]

    if "ticket_summary_substring" in expect:
        assert draft.ticket_summary is not None
        assert (
            expect["ticket_summary_substring"].lower()
            in draft.ticket_summary.lower()
        )


def test_pipeline_full_batch_aggregates_metrics(pipeline_env):
    """A whole-batch run produces a single PipelineRun with the right
    decision split and non-zero usage metrics."""
    run = pipeline_env(_FIXTURES)
    assert run.total == len(_FIXTURES)

    by_decision: dict[str, int] = {}
    for d in run.drafts:
        by_decision[d.decision] = by_decision.get(d.decision, 0) + 1

    expected_create = sum(1 for f in _FIXTURES if f["expect"]["decision"] == "create")
    expected_update = sum(1 for f in _FIXTURES if f["expect"]["decision"] == "update")
    expected_skip = sum(1 for f in _FIXTURES if f["expect"]["decision"] == "skip")

    assert by_decision.get("create", 0) == expected_create
    assert by_decision.get("update", 0) == expected_update
    assert by_decision.get("skip", 0) == expected_skip

    # Every LLM call accumulated 10/5 prompt/completion tokens in the
    # FakeLLM stub, so total > 0 confirms we counted correctly.
    assert run.total_tokens > 0
    assert run.elapsed_seconds >= 0
