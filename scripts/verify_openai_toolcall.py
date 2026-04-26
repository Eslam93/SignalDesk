"""Smoke test: verify OpenAI tool-calling end-to-end cycle.

Calls the API with a trivial `get_current_time` tool, executes the tool
when the model asks for it, feeds the result back, and confirms the
model returns a final natural-language answer.

Usage:
    uv run scripts/verify_openai_toolcall.py

Override the model via env:
    VERIFY_MODEL=gpt-5.4-mini uv run scripts/verify_openai_toolcall.py
"""

# /// script
# requires-python = ">=3.11"
# dependencies = [
#   "openai>=1.54.0",
#   "python-dotenv>=1.0.0",
# ]
# ///

from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from openai import OpenAI

ROOT = Path(__file__).resolve().parent.parent
# override=True so a stale empty shell var doesn't mask .env
load_dotenv(ROOT / ".env", override=True)

MODEL = os.getenv("VERIFY_MODEL", "gpt-5.4-nano")


def get_current_time(timezone_name: str = "UTC") -> str:
    """Return the current ISO-8601 time. Ignores tz_name in this smoke test."""
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "get_current_time",
            "description": "Get the current time as an ISO-8601 string.",
            "parameters": {
                "type": "object",
                "properties": {
                    "timezone_name": {
                        "type": "string",
                        "description": "IANA timezone name. Defaults to UTC.",
                    }
                },
                "required": [],
            },
        },
    }
]

TOOL_REGISTRY = {"get_current_time": get_current_time}


def main() -> int:
    if not os.getenv("OPENAI_API_KEY"):
        print("FAIL: OPENAI_API_KEY not set in env or .env.", file=sys.stderr)
        return 1

    client = OpenAI()
    messages: list[dict] = [
        {
            "role": "system",
            "content": "You answer using the provided tools. Always call a tool when one is relevant.",
        },
        {"role": "user", "content": "What time is it right now? Use the tool to check."},
    ]

    print(f"-> round 1: calling {MODEL} with tools...")
    resp1 = client.chat.completions.create(
        model=MODEL, messages=messages, tools=TOOLS
    )
    msg1 = resp1.choices[0].message

    if not msg1.tool_calls:
        print("FAIL: model did not request a tool call.", file=sys.stderr)
        print(f"  content: {msg1.content!r}", file=sys.stderr)
        return 1

    print(f"  [ok] model requested {len(msg1.tool_calls)} tool call(s)")
    messages.append(
        {
            "role": "assistant",
            "content": msg1.content,
            "tool_calls": [
                {
                    "id": tc.id,
                    "type": "function",
                    "function": {
                        "name": tc.function.name,
                        "arguments": tc.function.arguments,
                    },
                }
                for tc in msg1.tool_calls
            ],
        }
    )

    for tc in msg1.tool_calls:
        name = tc.function.name
        args = json.loads(tc.function.arguments or "{}")
        print(f"  -> executing {name}({args})")
        result = TOOL_REGISTRY[name](**args)
        print(f"  <- result: {result}")
        messages.append(
            {
                "role": "tool",
                "tool_call_id": tc.id,
                "content": result,
            }
        )

    print(f"-> round 2: sending tool result back to {MODEL}...")
    resp2 = client.chat.completions.create(
        model=MODEL, messages=messages, tools=TOOLS
    )
    msg2 = resp2.choices[0].message

    if msg2.tool_calls:
        print("FAIL: model kept requesting tools instead of finalizing.", file=sys.stderr)
        return 1

    if not msg2.content:
        print("FAIL: empty final message.", file=sys.stderr)
        return 1

    print("  [ok] final message received")
    print()
    print(f"Final answer: {msg2.content}")
    print()

    total_tokens = (resp1.usage.total_tokens or 0) + (resp2.usage.total_tokens or 0)
    print(f"Usage across both rounds: {total_tokens} tokens total")
    print()
    print("PASS: OpenAI tool-calling round-trip works end-to-end.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
