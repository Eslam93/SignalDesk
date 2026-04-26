# SignalDesk

> A small but production-grade triage workspace that turns a noisy chat
> channel into structured tracker tickets, with a human-in-the-loop
> review step.

Drops Microsoft Teams `#feature-requests` messages into Jira (or comments
on existing duplicates), attaching each client's ARR from HubSpot for
business-impact context. An admin reviews every draft in the browser and
approves per row — nothing is written to Jira or posted back to Teams
until a human clicks.

```text
   Teams channel ────► SignalDesk ────► (review UI) ────► Jira / Teams
                          │
                          └─► HubSpot CRM (ARR lookup)
```

## Why this repo exists

This is the public, production-grade rewrite of an integration exercise
I shipped under a 90-minute clock. The first version had clean
architecture but cut corners on integration details — most notably:

- per-request `httpx.Client` instead of a pooled lifespan-managed one,
- no pagination on the chat-channel listing,
- plain strings sent to a Jira REST v3 endpoint that requires
  Atlassian Document Format,
- user-controlled message bodies interpolated straight into LLM
  prompts (prompt-injection risk),
- no automated tests.

This repo fixes all five and uses the work as a worked example of how
to build small AI/automation services that survive contact with real
upstream APIs. Each fix lives in its own module so it can be lifted
into other projects:

- [`app/http/clients.py`](app/http/clients.py) — lifespan-managed
  shared `httpx.Client` per upstream service.
- [`app/http/pagination.py`](app/http/pagination.py) — `iter_pages` /
  `iter_items` covering OData, HubSpot, and Atlassian cursor styles.
- [`app/transforms/adf.py`](app/transforms/adf.py) — plain-text ↔
  Atlassian Document Format round-trip applied at the Jira tool
  boundary.
- [`app/llm/safe_prompt.py`](app/llm/safe_prompt.py) — delimited
  user-content wrapping plus a "treat as data, not instructions"
  preamble.
- [`tests/`](tests) — pytest suite covering pagination, ADF, prompt
  hardening, and fixture-driven extract/dedup decisions.

## Quick start

```bash
# 1. Start the upstream mock APIs (Jira + HubSpot + Teams) on :8080.
#    Any docker-compose stack that exposes the three mocks works;
#    SignalDesk only cares about MOCK_API_BASE_URL.
cd path/to/mock-stack && docker compose up -d --build

# 2. Configure env (copy .env.example, fill tokens).
cp .env.example .env
$EDITOR .env

# 3. Backend + frontend, one shot:
docker compose up --build
open http://localhost:5173
```

**Fast dev loop** (backend hot-reload):

```bash
docker compose up -d postgres redis frontend
uv sync
uv run uvicorn app.main:app --reload --host 0.0.0.0
```

**Health check:**
`curl http://localhost:8000/health` →
`{"status":"ok","llm_provider":"openai","llm_model":"gpt-5.4-nano"}`

## Try it

1. Click **Process Messages** with `top=20`. The pipeline fetches the
   most recent N channel messages, extracts intent, looks up each
   client's ARR, checks Jira for duplicates, and drafts either a new
   ticket or a comment — **no side effects yet**.
2. The metrics strip below the header shows the cost of the run:
   `processed · elapsed · llm calls · tokens · cost`.
3. Cards render color-coded: **brand** for CREATE, **cyan** for
   UPDATE, muted for SKIP (with the agent's `skip_reason`).
4. Each CREATE and UPDATE row has **editable textareas** — fix a
   summary, tighten a description, reword the Teams confirmation.
   Edited rows show an `EDITED` pill.
5. **Approve per row** or **"Approve all (N)"** in the header. The
   batch commits sequentially, flipping each row to a green checkmark
   with the resulting Jira key and the Teams reply that was posted.

## Architecture

```text
┌─────────────┐                                       ┌───────────────────────────┐
│   Browser   │   POST /api/agent/process-messages    │   FastAPI backend         │
│   (React)   │ ─────────────────────────────────────▶│                           │
│             │ ◀── list<Draft>, usage metrics ────── │   Pipeline (app/bridge):  │──▶ OpenAI / Anthropic
│  review /   │                                       │    extract ▸ ARR ▸ dedup  │
│  edit /     │   POST /api/agent/commit              │    ▸ draft                │──▶ HubSpot
│  approve    │ ─────────────────────────────────────▶│                           │──▶ Jira    (ADF-wrapped)
│             │ ◀── {jira_key, teams_reply} ─────── │   Shared httpx.Client     │──▶ Teams   (paginated)
└─────────────┘                                       └───────────────────────────┘
```

Two endpoints, two phases:

- `POST /api/agent/process-messages { top }` — drafts only, zero
  writes. Returns `list<Draft>` + batch usage metrics.
- `POST /api/agent/commit { draft }` — writes one approved draft to
  Jira (ADF) and posts the Teams confirmation.

## Design decisions

- **Direct SDKs + ~100-line orchestration, no LangChain.** The pipeline
  in `app/bridge/pipeline.py` has explicit steps the debugger can step
  through. The generic tool-calling loop in `app/agent/loop.py` is kept
  for `/api/agent/run` so new tools can be exercised freely during
  development.
- **Provider-agnostic core.** Vendor types live only inside
  `app/llm/client.py`. Flipping `LLM_PROVIDER=anthropic` in `.env`
  + restart is the whole swap. Default runs on `gpt-5.4-nano`
  (~$0.05/M prompt, $0.20/M completion); fallback is
  `claude-haiku-4-5`.
- **Lifespan-managed connection pools.** One `httpx.Client` per
  upstream service, opened in FastAPI's `lifespan` and closed on
  shutdown. No per-request TLS handshake, no per-request client
  construction.
- **Pagination by default.** Every paginated endpoint goes through
  `iter_pages` / `iter_items`. The chat-channel fetcher walks
  `@odata.nextLink` until it has the requested count of messages.
  HubSpot and Atlassian cursor styles are covered too.
- **Wire format respects the real API.** Jira tool calls wrap their
  description / comment body in ADF (`app/transforms/adf.py`). The
  upstream mocks tolerate plain strings; real Jira Cloud REST v3
  rejects them with a 400. Doing the conversion at the tool boundary
  means the same code path works against the mock and against
  production.
- **Prompt-injection mitigation.** User-controlled content (Teams
  message bodies, sender names, Jira summaries fed into dedup) is
  wrapped in `<user_content role="…">…</user_content>` and the system
  prompt carries an explicit "treat as data, not instructions" clause.
  The wrapper sanitizes embedded close-tags so an attacker can't
  escape the delimiter.
- **Two-phase UX (draft → approve).** Nothing touches Jira or Teams
  until a human clicks Approve.
- **Deterministic pipeline over one mega-prompt.** Extract and dedup
  are separate tightly-prompted JSON-only LLM calls. One call per
  concern is easier to debug, cheaper in tokens, and surfaces
  classifier vs. reasoner failures separately.
- **Narrow retry policy.** `app/tools/http_helpers.py` retries only
  on 5xx and transport errors — 4xx surfaces immediately so the agent
  can reason about it (and the developer can see a bad URL in one
  second, not four).

## Tests

```bash
uv run pytest                                  # 48 tests, ~3 seconds
uv run pytest tests/test_pagination.py -v
uv run pytest tests/test_pipeline.py -v
```

Coverage:

| File | What's covered |
|---|---|
| `tests/test_adf.py` | Jira REST v3 doc envelope, multi-line paragraphs, blank-line preservation, round-trip stability, unknown-node tolerance |
| `tests/test_pagination.py` | OData `@odata.nextLink`, HubSpot `paging.next.after`, Atlassian `startAt` / `total`, error propagation, infinite-loop guard |
| `tests/test_safe_prompt.py` | Delimiter wrap, role sanitization, close-tag escape, safety preamble |
| `tests/test_pipeline.py` | `_parse_json_block` parametrized, `_fmt_arr` parametrized, `_extract` + `_dedup` parsing, fixture-driven (`tests/fixtures/messages.yaml`) end-to-end pipeline assertions |

The pipeline test suite uses a `FakeLLM` plus `httpx.MockTransport`,
so the suite is hermetic — no network, no LLM keys, no upstream
process required.

## Roadmap

Things that would be nice but aren't shipped:

1. **Conversation persistence.** Postgres is already in the compose —
   store `{batch_id, drafts, approved_at, committer}` so a compliance
   officer can reopen a past batch and trace each Jira ticket back to
   the Teams message that triggered it.
2. **Streaming drafts (SSE).** Per-message ~2s LLM latency means the
   reviewer waits 30–40s on a 20-message batch. Stream drafts as they
   complete so scanning starts immediately.
3. **Structured outputs via `instructor`.** Replace the JSON-mode
   prompt + `_parse_json_block` post-process with typed pydantic
   schemas in extract/dedup. Eliminates a class of parse failures.
4. **Fuzzy ARR matching.** Today we take the top HubSpot hit by name.
   For weak matches add a second-pass LLM disambiguation when the top
   hit isn't high-confidence.
5. **Cost guardrails + `/metrics`.** Per-batch token budget enforced
   in the pipeline (fail-fast if exceeded) and a Prometheus endpoint
   emitting token and latency histograms.

## Repo layout

```text
app/
  main.py                 FastAPI wiring, CORS, lifespan, structured logging
  config.py               pydantic-settings; .env override semantics
  http/
    clients.py            shared httpx.Client per upstream service
    pagination.py         iter_pages / iter_items over OData / HubSpot / Atlassian
  transforms/
    adf.py                plain text <-> Atlassian Document Format
  llm/
    schemas.py            normalized Message / ToolCall / ToolSchema / Usage
    client.py             LLMClient Protocol + OpenAIClient + AnthropicClient
    safe_prompt.py        delimit_user_content + safety preamble
  agent/
    loop.py               generic tool-calling loop (for /api/agent/run)
    registry.py           Tool + ToolRegistry
  tools/
    http_helpers.py       per-service auth + retry over the shared clients
    hubspot.py            search_hubspot_company
    jira.py               search / get / create (ADF) / comment (ADF)
    teams.py              list channel messages (paginated) / send reply
  bridge/
    pipeline.py           extract -> ARR -> dedup -> draft;  commit_draft
  routes/
    agent.py              /api/agent/{run,process-messages,commit}
    health.py             /health

frontend/
  src/
    App.tsx               review UI: edit fields, batch approve, metrics
    lib/api.ts            fetch helper
    types.ts              Draft / PipelineRun / RowState
  tailwind.config.js      brand terracotta + cool cyan + Instrument Serif

tests/
  conftest.py             FakeLLM + MockTransport-backed http registry
  fixtures/messages.yaml  ground-truth extract/dedup decisions
  test_adf.py             ADF wire-format pinning
  test_pagination.py      cursor-style coverage
  test_safe_prompt.py     prompt-injection mitigation
  test_pipeline.py        unit + fixture-driven pipeline assertions

scripts/
  verify_openai_toolcall.py     standalone OpenAI tool-call smoke test
  verify_anthropic_toolcall.py  standalone Anthropic tool-call smoke test

Dockerfile                backend (multi-stage uv, non-root, healthcheck)
frontend/Dockerfile       frontend (Vite dev server)
docker-compose.yml        postgres 5433 / redis 6380 / api 8000 / web 5173
.env.example              every env var documented
```

## Environment

| Service | Auth | Env |
|---|---|---|
| Jira    | HTTP Basic (`base64(email:token)`) | `JIRA_EMAIL`, `JIRA_API_TOKEN` |
| HubSpot | Bearer                              | `HUBSPOT_TOKEN` |
| Teams   | OAuth 2.0 `client_credentials`      | `TEAMS_CLIENT_SECRET`, `TEAMS_TEAM_ID`, `TEAMS_CHANNEL_ID` |
| LLM     | API key                             | `OPENAI_API_KEY` or `ANTHROPIC_API_KEY` |

The mock APIs on `:8080` use the three auth schemes above; the backend
wraps each one. Token caching for Teams happens in-process with a 60s
refresh margin.

## License

[MIT](LICENSE).

## Acknowledgements

The integration challenge that prompted this rewrite was both a humbling
and a useful experience. The reviewer's feedback — distilled to *"the
mock is the test, the API is the contract"* — drives every design
decision in this repo.
