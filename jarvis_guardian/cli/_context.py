"""
Attached-context gathering for the client hooks.

When a user attaches a file (e.g. `@config/abc` in Claude Code / Cursor), the
hook payload carries the *mention* text, not the file's contents — so scanning
the prompt alone would miss secrets living inside the attached file. This module
resolves attachments to their actual content and scans that content chunk by
chunk through the server, so the file body is inspected, not the `@mention`.

Sources of attached content:
  1. `@path` mentions in the prompt → read the file from disk (cwd-relative).
  2. content-bearing fields in the payload (attachments/files/context/...).

The typed prompt is scanned first (fast path); attachments are only scanned if
the prompt is clean, and scanning stops at the first sensitive chunk.
"""
from __future__ import annotations

import re
from pathlib import Path

from jarvis_guardian.cli import _server
from jarvis_guardian.cli._audit import _debug_log

_MENTION_RE = re.compile(r"@([^\s`'\"<>|]+)")
_MAX_FILE_BYTES = 262_144     # 256 KB read cap per file
_MAX_FILES = 12               # cap attachments per prompt
_CHUNK_CHARS = 6_000          # scan chunk size (server caps at 8000)
_MAX_CHUNKS = 25              # cap chunks per attachment
_CONTENT_KEYS = ("attachments", "files", "context", "documents", "selection", "code")


def _cwd() -> Path:
    try:
        return Path.cwd()
    except (PermissionError, OSError):
        return Path.home()


def _read_text_file(p: Path) -> str | None:
    try:
        if not p.is_file():
            return None
        with open(p, "rb") as fh:
            raw = fh.read(_MAX_FILE_BYTES)
        if b"\x00" in raw:            # crude binary guard
            return None
        return raw.decode("utf-8", errors="replace")
    except OSError:
        return None


def _resolve_mentions(prompt: str, cwd: Path) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    seen: set[str] = set()
    for raw in _MENTION_RE.findall(prompt or ""):
        rel = raw.rstrip(".,;:)]}")
        if not rel or rel in seen:
            continue
        seen.add(rel)
        p = Path(rel) if rel.startswith("/") else (cwd / rel)
        content = _read_text_file(p)
        if content and content.strip():
            out.append((f"@{rel}", content))
    return out


def _collect_content(val, out: list[tuple[str, str]], label: str) -> None:
    if isinstance(val, str):
        if len(val.strip()) >= 8:
            out.append((label, val))
    elif isinstance(val, list):
        for i, item in enumerate(val):
            _collect_content(item, out, f"{label}[{i}]")
    elif isinstance(val, dict):
        name = str(val.get("path") or val.get("name") or val.get("filename") or label)
        for k in ("content", "text", "body", "value", "data"):
            if k in val:
                _collect_content(val[k], out, name)


def _payload_attachments(payload: dict) -> list[tuple[str, str]]:
    out: list[tuple[str, str]] = []
    for key in _CONTENT_KEYS:
        if key in payload:
            _collect_content(payload[key], out, key)
    return out


def gather_attachments(payload: dict, prompt: str) -> list[tuple[str, str]]:
    """Return [(label, content)] of attached files to scan, deduped by content."""
    items = _resolve_mentions(prompt, _cwd()) + _payload_attachments(payload)
    deduped: list[tuple[str, str]] = []
    seen: set[str] = set()
    for label, content in items:
        h = content[:200] + str(len(content))
        if h in seen:
            continue
        seen.add(h)
        deduped.append((label, content))
        if len(deduped) >= _MAX_FILES:
            _debug_log(f"[context] attachment cap reached ({_MAX_FILES}) — remaining skipped")
            break
    return deduped


def _chunks(text: str) -> list[str]:
    return [text[i:i + _CHUNK_CHARS] for i in range(0, len(text), _CHUNK_CHARS)][:_MAX_CHUNKS]


