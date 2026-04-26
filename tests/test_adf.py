"""Tests for ``app.transforms.adf``.

The post-mortem flagged that sending plain strings where Jira REST v3
requires ADF was the highest-impact integration bug. These tests pin
the exact wire shape so any regression triggers a failure rather than
silently passing the mock and 400ing real Jira.
"""

from __future__ import annotations

from app.transforms.adf import ADF_VERSION, adf_to_text, text_to_adf


def test_single_line_produces_single_paragraph():
    doc = text_to_adf("hello world")
    assert doc == {
        "type": "doc",
        "version": ADF_VERSION,
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": "hello world"}],
            }
        ],
    }


def test_multiline_text_becomes_one_paragraph_per_line():
    doc = text_to_adf("line one\nline two\nline three")
    paragraphs = doc["content"]
    assert len(paragraphs) == 3
    assert paragraphs[0]["content"][0]["text"] == "line one"
    assert paragraphs[1]["content"][0]["text"] == "line two"
    assert paragraphs[2]["content"][0]["text"] == "line three"


def test_empty_string_yields_minimal_doc():
    doc = text_to_adf("")
    assert doc["type"] == "doc"
    assert doc["version"] == ADF_VERSION
    # One empty paragraph — Jira renders a visible blank.
    assert len(doc["content"]) == 1
    assert doc["content"][0] == {"type": "paragraph"}


def test_none_is_treated_as_empty():
    # Defensive — pipeline shouldn't pass None, but the upstream
    # contract is "no rejection on missing input".
    doc = text_to_adf(None)  # type: ignore[arg-type]
    assert doc["type"] == "doc"


def test_blank_line_between_paragraphs_preserved():
    doc = text_to_adf("a\n\nb")
    paragraphs = doc["content"]
    assert len(paragraphs) == 3
    assert paragraphs[0]["content"][0]["text"] == "a"
    # Middle paragraph is empty — no content key.
    assert "content" not in paragraphs[1]
    assert paragraphs[2]["content"][0]["text"] == "b"


def test_round_trip_preserves_plain_text():
    original = "Requester: Jane\nClient: Acme\nARR: $200,000\n\nDetails: ..."
    assert adf_to_text(text_to_adf(original)) == original


def test_adf_to_text_handles_unknown_block_types():
    # Future-compat: we don't crash on ADF nodes we don't emit ourselves.
    foreign = {
        "type": "doc",
        "version": 1,
        "content": [
            {
                "type": "paragraph",
                "content": [{"type": "text", "text": "ok"}],
            },
            {"type": "rule"},  # Horizontal rule — we don't emit, shouldn't crash.
            {
                "type": "bulletList",
                "content": [
                    {
                        "type": "listItem",
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [{"type": "text", "text": "first"}],
                            }
                        ],
                    },
                    {
                        "type": "listItem",
                        "content": [
                            {
                                "type": "paragraph",
                                "content": [{"type": "text", "text": "second"}],
                            }
                        ],
                    },
                ],
            },
        ],
    }
    result = adf_to_text(foreign)
    assert "ok" in result
    assert "first" in result
    assert "second" in result


def test_adf_to_text_returns_empty_for_non_doc_input():
    assert adf_to_text({}) == ""
    assert adf_to_text({"type": "paragraph"}) == ""
    assert adf_to_text("not a dict") == ""  # type: ignore[arg-type]


def test_top_level_document_envelope_matches_jira_spec():
    # Jira REST v3 specifically requires {"type": "doc", "version": 1, "content": [...]}.
    # Pin this so a regression that emits version: 2 or omits the version
    # surfaces immediately rather than failing at request time.
    doc = text_to_adf("anything")
    assert set(doc.keys()) == {"type", "version", "content"}
    assert doc["type"] == "doc"
    assert doc["version"] == 1
    assert isinstance(doc["content"], list)
