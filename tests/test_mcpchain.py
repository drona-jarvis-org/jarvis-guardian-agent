"""The call-level filter: skip the plumbing of an MCP chain, never content."""
import pytest

from jarvis_guardian.cli import _mcpchain


@pytest.fixture(autouse=True)
def _isolated_seen(tmp_path, monkeypatch):
    monkeypatch.setattr(_mcpchain, "_seen_path",
                        lambda: tmp_path / "reviewed_results.json")


PAGE = ("Case notes for Priya Sharma, PAN ABCDE1234F, admitted 4 March "
        "with a fractured wrist. Contact 98200 12345.")


def test_a_real_document_is_reviewed():
    ok, why = _mcpchain.should_review(
        {"content": [{"type": "text", "text": PAGE}]}, tool_name="mcp__conf__get")
    assert ok, why


def test_a_pagination_cursor_is_not():
    """Nothing but a cursor and a flag -- there is no content to leak."""
    ok, why = _mcpchain.should_review(
        {"nextCursor": "eyJvZmZzZXQiOjUwfQ==", "hasMore": True},
        tool_name="mcp__conf__search")
    assert not ok and "no substantive content" in why


def test_an_empty_envelope_is_not():
    ok, _ = _mcpchain.should_review({"content": []}, tool_name="mcp__x__list")
    assert not ok


def test_the_same_page_twice_is_reviewed_once():
    """Re-asking about text the user already answered for teaches them to
    click through the dialog that matters."""
    body = {"content": [{"type": "text", "text": PAGE}]}
    assert _mcpchain.should_review(body, tool_name="t")[0] is True
    ok, why = _mcpchain.should_review(body, tool_name="t")
    assert not ok and "already reviewed" in why


def test_different_content_is_always_reviewed():
    first = {"content": [{"type": "text", "text": PAGE}]}
    second = {"content": [{"type": "text", "text": PAGE + " Also card 4111111111111111."}]}
    assert _mcpchain.should_review(first, tool_name="t")[0] is True
    assert _mcpchain.should_review(second, tool_name="t")[0] is True


def test_a_listing_is_still_reviewed():
    """A directory of filenames can carry names and case numbers. Deciding
    it is 'only a listing' is exactly the guess this gate exists to avoid."""
    listing = {"content": [{"type": "text", "text":
        "priya-sharma-discharge.pdf\narjun-nair-claim-2024.pdf\n"
        "lori-brown-medical-history.pdf\nkevin-hart-insurance.pdf"}]}
    ok, why = _mcpchain.should_review(listing, tool_name="mcp__fs__list")
    assert ok, why


def test_plumbing_alone_does_not_make_a_result_reviewable():
    """A long bearer token and endpoint URL are not the user's data. Once
    _toolscan's metadata keys are stripped nothing substantive is left."""
    ok, why = _mcpchain.should_review(
        {"url": "https://wiki.example.com/rest/api/content/12345?expand=body.storage",
         "authorization": "Bearer " + "x" * 120,
         "request_id": "req-0b9a1c2d3e4f5061728394a5b6c7d8e9"},
        tool_name="mcp__conf__fetch")
    assert not ok and "no substantive content" in why


def test_the_filter_agrees_with_the_scanner_about_what_is_content():
    """If this filter counted different text than the scanner does, it could
    skip a result the scanner would have flagged."""
    from jarvis_guardian.cli._toolscan import _METADATA_KEYS, _collect_strings
    raw = {"url": "https://x.test/a", "content": [{"type": "text", "text": PAGE}]}
    out = []
    _collect_strings(raw, out, skip_keys=_METADATA_KEYS)
    assert _mcpchain.substantive_text(raw) == "\n".join(s for _, s in out)
