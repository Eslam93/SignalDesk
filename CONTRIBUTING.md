# Contributing

Thanks for the interest. This is a personal side project, but pull
requests and issues are welcome — especially around the upstream API
shapes if you've worked against the real services and noticed where
the abstractions (pagination, ADF, auth) are wrong or incomplete.

## Filing an issue

Helpful issues include:

- The shape of the request you sent (URL, headers minus secrets, body).
- The shape of the response you received.
- What you expected vs. what happened.
- Which upstream service version you were running against (mock vs.
  real Jira Cloud / Microsoft Graph / HubSpot).

## Sending a pull request

1. Fork and create a branch off `main`.
2. Run the test suite locally:
   ```bash
   uv sync
   uv run pytest
   ```
3. Add tests for new behaviour. The fixture-driven pipeline tests
   (`tests/fixtures/messages.yaml`) often let you assert a new
   ground-truth case without touching Python.
4. Keep changes small and focused — one logical change per PR.
5. Update the README if you've added a module, env var, or CLI step.

## Style

- **Python**: Black-compatible 4-space indent, ruff rules in
  `pyproject.toml`. Type-annotate function signatures.
- **TypeScript**: keep it simple — no class components, prefer hooks.
- **Commits**: conventional-commit-ish (`feat:`, `fix:`, `docs:`,
  `test:`, `refactor:`, `chore:`).

## Out of scope

- Switching to a different LLM-orchestration framework (LangChain,
  LangGraph, CrewAI, etc.). The whole point of this repo is to show
  that direct SDK + ~100 lines is enough.
- Anything that requires committed credentials. Tokens and API keys
  always live in `.env` (which is git-ignored).

## Code of Conduct

Be respectful. Disagreements about technical decisions are welcome and
healthy; personal attacks are not. Project maintainers reserve the
right to close issues or PRs that violate this.
