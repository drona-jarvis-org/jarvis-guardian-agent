"""Which MCP results are worth reviewing, and which are the plumbing.

An MCP read is rarely one call. Claude lists a space, searches it, opens a
page, pages through it, and only the last of those carries the document the
user cares about. PostToolUse fires on every one, so a single "read that
Confluence page" could put four review dialogs in front of someone, three of
them about a directory listing and a pagination cursor.

_toolscan already strips plumbing KEYS from inside a result -- the envelope's
own URL, the connector's bearer token. This is the call-level counterpart:
whether a whole result is worth sending at all.

TWO RULES, AND WHY NEITHER OPENS A HOLE. This is a DLP gate, so "send less"
has to mean "send less of what was never data", not "take a chance".

  1. Nothing substantive left. After the plumbing keys are removed, what
     remains is shorter than one line of prose. A handshake, an ack, an
     empty page, a bare cursor. There is no content to leak because there is
     no content.

  2. Already reviewed, byte for byte. The exact same text was reviewed
     earlier in this session, so the user has already answered for it. Re-
     asking does not protect anything; it trains people to click through.
     New content hashes differently and is always reviewed.

Neither rule skips text this session has not already shown someone. Anything
that does not match them is scanned exactly as before -- in particular a
listing IS reviewed, because a directory of filenames can carry names and
case numbers, and deciding it was "only a listing" would be the kind of
guess this gate exists to avoid.
"""
from __future__ import annotations

import hashlib
import json
import time
from pathlib import Path

# Shorter than this, after plumbing is stripped, and there is nothing a
# person could meaningfully review. One short sentence is ~40 characters.
_MIN_SUBSTANTIVE_CHARS = 40

# How long a review stays answered. Long enough to cover the call chain of
# one task, short enough that a document revisited in a later sitting is put
# in front of the user again.
_SEEN_TTL_S = 3600.0
_SEEN_MAX = 500


def _seen_path() -> Path:
    d = Path.home() / ".jarvis_guardian"
    d.mkdir(parents=True, exist_ok=True)
    return d / "reviewed_results.json"


def _load_seen() -> dict:
    try:
        p = _seen_path()
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:
        return {}


def _save_seen(data: dict) -> None:
    try:
        _seen_path().write_text(json.dumps(data, ensure_ascii=False),
                                encoding="utf-8")
    except OSError:
        pass


def _digest(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()


def substantive_text(raw) -> str:
    """The reviewable text in a tool result, plumbing keys already removed.

    Uses _toolscan's own collector so this and the scan agree exactly on
    what counts as content -- a filter that disagreed with the scanner could
    skip a result the scanner would have flagged.
    """
    from jarvis_guardian.cli._toolscan import _METADATA_KEYS, _collect_strings

    out: list = []
    _collect_strings(raw, out, skip_keys=_METADATA_KEYS)
    return "\n".join(s for _, s in out if isinstance(s, str))


def should_review(raw, *, tool_name: str = "") -> tuple[bool, str]:
    """(review?, why-not). See the module docstring for the two rules."""
    text = substantive_text(raw).strip()
    if len(text) < _MIN_SUBSTANTIVE_CHARS:
        return False, f"no substantive content ({len(text)} chars after plumbing)"

    now = time.time()
    seen = _load_seen()
    fresh = {k: v for k, v in seen.items()
             if now - float(v.get("ts") or 0) <= _SEEN_TTL_S}

    key = _digest(text)
    if key in fresh:
        return False, "identical content already reviewed this session"

    fresh[key] = {"ts": now, "tool": tool_name, "chars": len(text)}
    if len(fresh) > _SEEN_MAX:
        for k in sorted(fresh, key=lambda k: fresh[k]["ts"])[:len(fresh) - _SEEN_MAX]:
            fresh.pop(k, None)
    _save_seen(fresh)
    return True, ""
