"""
Client-side download/URL guard — extract the URLs a shell command would fetch
from, and check them against the Jarvis Server whitelist.

Detection covers two cases:
  1. explicit URLs in the command (curl/wget/git/ssh, or any http(s)/ftp URL)
  2. package-manager installs with no literal URL (pip/npm/brew/…), mapped to
     the registry host they'd hit — so "pip install requests" is checked
     against pypi.org.

The check is deterministic and server-side (the whitelist lives there). This
module only finds candidate URLs; the hook decides how to prompt (native
allow/deny/ask on Claude Code + Cursor; block-with-reason on Codex).
"""
from __future__ import annotations

import re

from jarvis_guardian.cli._audit import _debug_log

_URL_RE = re.compile(r"\b((?:https?|ftp|git|ssh)://[^\s'\"`<>|\\]+)", re.IGNORECASE)

# command signature → registry host the download comes from
_PACKAGE_REGISTRIES: list[tuple[str, str]] = [
    (r"\bpip3?\s+install\b",                    "https://pypi.org"),
    (r"\bpip3?\s+download\b",                   "https://pypi.org"),
    (r"\buv\s+(pip\s+)?(install|add)\b",        "https://pypi.org"),
    (r"\bpoetry\s+add\b",                       "https://pypi.org"),
    (r"\bnpm\s+(install|i|add|ci)\b",           "https://registry.npmjs.org"),
    (r"\bpnpm\s+(install|add|i)\b",             "https://registry.npmjs.org"),
    (r"\byarn\s+(add|install)\b",               "https://registry.yarnpkg.com"),
    (r"\bbun\s+(add|install|i)\b",              "https://registry.npmjs.org"),
    (r"\bgem\s+install\b",                      "https://rubygems.org"),
    (r"\bcargo\s+(install|add)\b",              "https://crates.io"),
    (r"\bgo\s+(get|install)\b",                 "https://proxy.golang.org"),
    (r"\bbrew\s+(install|reinstall|upgrade)\b", "https://formulae.brew.sh"),
    (r"\bapt(-get)?\s+install\b",               "https://deb.debian.org"),
    (r"\bapk\s+add\b",                          "https://dl-cdn.alpinelinux.org"),
    (r"\bcomposer\s+require\b",                 "https://packagist.org"),
]


def extract_urls(command: str) -> list[str]:
    """URLs a shell command would fetch: explicit URLs + package-manager
    registries. Deduped, order-preserving, trailing shell punctuation trimmed."""
    if not command:
        return []
    found: list[str] = []
    seen: set[str] = set()
    for m in _URL_RE.finditer(command):
        u = m.group(1).rstrip(").,;'\"`")
        if u not in seen:
            seen.add(u)
            found.append(u)
    for pattern, registry in _PACKAGE_REGISTRIES:
        if re.search(pattern, command) and registry not in seen:
            seen.add(registry)
            found.append(registry)
    if found:
        _debug_log(f"[urlguard] extracted {len(found)} url(s) from command")
    return found
