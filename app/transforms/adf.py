"""Plain text <-> Atlassian Document Format (ADF) round-trips.

Jira Cloud REST v3 requires ``description`` and comment ``body`` fields
to be ADF documents. The mock APIs that ship with this project tolerate
plain strings for both — they auto-convert internally — but the real
service rejects plain strings with HTTP 400. Calling code should never
pass a string straight through to a Jira write. Every Jira tool calls
:func:`text_to_adf` at its boundary so the request body matches the
real spec regardless of upstream leniency.

ADF reference: https://developer.atlassian.com/cloud/jira/platform/apis/document/structure/

We only emit the subset we actually use: a ``doc`` with one or more
``paragraph`` nodes, each containing a single ``text`` node. That's
enough to express the descriptions and comments the agent produces. If
richer formatting (lists, code blocks, links) is added later, extend
this module rather than open-coding ADF in the tools.
"""

from __future__ import annotations

from typing import Any

ADF_VERSION = 1


def text_to_adf(plain: str) -> dict[str, Any]:
    """Wrap a plain-text string in a minimal ADF document.

    Each line of input becomes its own paragraph. Empty lines collapse
    to empty paragraphs (Jira renders these as visible vertical space,
    matching how a human would expect their text to appear).

    The output shape is the canonical ADF "document" envelope:

    .. code-block:: json

        {
          "type": "doc",
          "version": 1,
          "content": [
            {
              "type": "paragraph",
              "content": [{"type": "text", "text": "...line 1..."}]
            },
            ...
          ]
        }
    """
    if plain is None:
        plain = ""
    lines = plain.split("\n")
    paragraphs: list[dict[str, Any]] = []
    for line in lines:
        node: dict[str, Any] = {"type": "paragraph"}
        if line:
            node["content"] = [{"type": "text", "text": line}]
        # Empty lines: paragraph with no content. Jira tolerates this.
        paragraphs.append(node)
    return {
        "type": "doc",
        "version": ADF_VERSION,
        "content": paragraphs,
    }


def adf_to_text(doc: dict[str, Any]) -> str:
    """Best-effort inverse of :func:`text_to_adf`.

    Used by tests to assert round-trip stability and by future code that
    needs to display an ADF body in a non-Jira surface (e.g. a UI
    preview). The output is intentionally lossy for any node type we
    don't emit ourselves — links, mentions, code blocks etc. flatten to
    their visible text content.
    """
    if not isinstance(doc, dict) or doc.get("type") != "doc":
        return ""
    out: list[str] = []
    for node in doc.get("content") or []:
        out.append(_render_block(node))
    return "\n".join(out)


def _render_block(node: dict[str, Any]) -> str:
    node_type = node.get("type")
    children = node.get("content") or []

    if node_type == "paragraph":
        return "".join(_render_inline(c) for c in children)
    if node_type == "heading":
        # Render headings as plain lines; we don't try to round-trip the
        # heading level since text_to_adf never produces headings.
        return "".join(_render_inline(c) for c in children)
    if node_type in {"bulletList", "orderedList"}:
        # Each list item becomes its own line, prefixed with a bullet.
        items: list[str] = []
        for item in children:
            for sub in item.get("content") or []:
                items.append("- " + _render_block(sub))
        return "\n".join(items)
    if node_type == "codeBlock":
        return "".join(_render_inline(c) for c in children)
    # Fallback: render children inline.
    return "".join(_render_inline(c) for c in children)


def _render_inline(node: dict[str, Any]) -> str:
    if node.get("type") == "text":
        return str(node.get("text", ""))
    if node.get("type") == "hardBreak":
        return "\n"
    # Unknown inline node — render its children if any.
    children = node.get("content") or []
    return "".join(_render_inline(c) for c in children)
