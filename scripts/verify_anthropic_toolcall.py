"""Smoke test: verify Anthropic tool-use end-to-end cycle.

Mirrors scripts/verify_openai_toolcall.py but for the Anthropic Messages
API. Useful for:
- Confirming ANTHROPIC_API_KEY is set and resolves.
- Confirming the configured model supports tool use.
- Sanity-check round-trip before flipping LLM_PROVIDER=anthropic.

Usage:
    uv run scripts/verify_anthropic_toolcall.py

Override the model:
    VERIFY_MODEL=claude-sonnet-4-6 uv run scripts/verify_anthropic_toolcall.py
"""

# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "anthropic>=0.40",
#   "python-dotenv>=1.0.0",
# ]
# ///

from __future__ import annotations

import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from anthropic import Anthropic
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
# override=True so a stale empty shell var doesn't mask .env
load_dotenv(ROOT / ".env", override=True)

MODEL = os.getenv("VERIFY_MODEL", "claude-haiku-4-5")


def get_current_time(timezone_name: str = "UTC") -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


TOOLS = [
    {
        "name": "get_current_time",
        "description": "Get the current time as an ISO-8601 string.",
        "input_schema": {
            "type": "object",
            "properties": {
                "timezone_name": {
                    "type": "string",
                    "description": "IANA timezone name. Defaults to UTC.",
                }
            },
            "required": [],
        },
    }
]

TOOL_REGISTRY = {"get_current_time": get_current_time}


def main() -> int:
    if not os.getenv("ANTHROPIC_API_KEY"):
        print("FAIL: ANTHROPIC_API_KEY not set in env or .env.", file=sys.stderr)
        return 1

    client = Anthropic()
    messages: list[dict] = [
        {"role": "user", "content": "What time is it right now? Use the tool to check."},
    ]

    print(f"-> round 1: calling {MODEL} with tools...")
    resp = client.messages.create(
        model=MODEL,
        max_tokens=1024,
        messages=messages,
        tools=TOOLS,
    )

    tool_uses = [b for b in resp.content if b.type == "tool_use"]
    if not tool_uses:
        print("FAIL: model did not emit any tool_use block.", file=sys.stderr)
        text = "\n".join(b.text for b in resp.content if b.type == "text")
        print(f"  content: {text!r}", file=sys.stderr)
        return 1

    print(f"  [ok] model requested {len(tool_uses)} tool_use block(s)")

    # Append the full assistant content back as-is.
    messages.append({"role": "assistant", "content": resp.content})

    # Execute tools and send results as a user message with tool_result blocks.
    tool_results: list[dict] = []
    for tu in tool_uses:
        print(f"  -> executing {tu.name}({dict(tu.input) if tu.input else {}})")
        result = TOOL_REGISTRY[tu.name](**(dict(tu.input) if tu.input else {}))
        print(f"  <- result: {result}")
        tool_results.append(
            {
                "type": "tool_result",
                "tool_use_id": tu.id,
                "content": result,
            }
        )
    messages.append({"role": "user", "content": tool_results})

    print(f"-> round 2: sending tool results back to {MODEL}...")
    resp2 = client.messages.create(
        model=MODEL,
        max_tokens=1024,
        messages=messages,
        tools=TOOLS,
    )

    final_text = "\n".join(b.text for b in resp2.content if b.type == "text")
    if not final_text:
        print("FAIL: empty final message.", file=sys.stderr)
        return 1

    print("  [ok] final message received")
    print()
    print(f"Final answer: {final_text}")
    print()

    total_tokens = (
        (resp.usage.input_tokens + resp.usage.output_tokens)
        + (resp2.usage.input_tokens + resp2.usage.output_tokens)
    )
    print(f"Usage across both rounds: {total_tokens} tokens total")
    print()
    print("PASS: Anthropic tool-use round-trip works end-to-end.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
