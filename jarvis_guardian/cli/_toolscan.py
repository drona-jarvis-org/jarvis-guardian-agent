"""
Tool-result review — shared across the Claude Code / Cursor / Codex
post-tool-use hooks.

UserPromptSubmit and PreToolUse only ever see what the USER supplies (typed
text, attached files, a file path about to be read). They have no visibility
into what a tool call — especially an MCP tool like a Confluence/Jira/Slack
fetch — hands BACK to the model. A page body pulled from a wiki can contain a
plaintext credential just as easily as a prompt can, so it needs the same
scan-then-ask-then-remediate treatment the prompt gets, applied to the tool's
result instead.

Previously this module (and _pii.py's tool-result functions it duplicated)
silently auto-remediated: mask the credential half unconditionally, then
either anonymise the PII half (gateway routed) or redact it to placeholders
(no gateway) — never asking, and never telling the user what was actually
found. review_and_remediate() below replaces all of that with the same
scan -> describe what was found -> ask -> apply flow the prompt-submission
hooks already use (see _audit.show_block_dialog_once), so a Confluence page
carrying a credential and PII gets exactly the same "here's what was found,
choose Mask & Send / Anonymise / Stop" treatment a typed prompt does, instead
of being silently rewritten.

Tool results show up in different shapes per IDE (a plain string for shell
output, a nested MCP JSON envelope like {"content": [{"type": "text",
"text": "..."}]} for MCP calls) — `_collect_strings` walks any of those
shapes uniformly so one implementation covers all of them.
"""
from __future__ import annotations

import copy
import hashlib

from jarvis_guardian.cli import _inspect, _server

_MAX_TEXT_CHARS = 150_000   # cap total text extracted from one tool result

# Keys that hold tool-call PLUMBING, not the data a tool call returned — an
# MCP envelope's own connection/resource URL, an id/trace header, an auth
# token embedded in a response envelope by a connector. These must never be
# scanned or remediated: a Confluence page's OWN content should be reviewed,
# but the MCP transport's endpoint URL or the connector's own bearer token is
# not "your data," and rewriting it corrupts the tool call rather than
# protecting anything. Matched case-insensitively against the last path
# segment (the dict key) leading to a string leaf; string list indices never
# match, so this only ever suppresses whole dict subtrees, not the content
# blocks a list of them normally contains.
_METADATA_KEYS = frozenset({
    # Addressing / transport
    "uri", "url", "endpoint", "href", "link", "links", "_links", "self",
    "baseurl", "base_url", "next", "prev", "previous", "webui", "tinyui",
    "downloadurl", "download_url", "avatar", "avatarurls", "avatar_urls",
    "icon", "iconurl", "icon_url",
    # Envelope
    "_meta", "meta", "metadata",
    "mimetype", "mime_type", "contenttype", "content_type",
    # Correlation ids
    "id", "requestid", "request_id", "traceid", "trace_id", "spanid", "span_id",
    "sessionid", "session_id", "connectionid", "connection_id",
    # The connector's OWN credentials — never the user's data, and rewriting
    # one corrupts the tool call rather than protecting anything.
    "apikey", "api_key", "token", "accesstoken", "access_token",
    "refreshtoken", "refresh_token", "idtoken", "id_token", "bearer",
    "clientid", "client_id", "clientsecret", "client_secret",
    "auth", "authorization", "credential", "credentials",
    "secret", "password", "passwd", "pwd",
    "cookie", "cookies", "set_cookie", "setcookie",
    "signature", "headers", "header", "connection", "connectionstring",
    "connection_string",
})


def _collect_strings(value, out: list, path: tuple = (), skip_keys: frozenset = frozenset()) -> None:
    """Collect (path, string) leaves from an arbitrary JSON-like structure,
    never descending into a dict value whose key is in `skip_keys`."""
    if isinstance(value, str):
        if value:
            out.append((path, value))
    elif isinstance(value, list):
        for i, item in enumerate(value):
            _collect_strings(item, out, path + (i,), skip_keys)
    elif isinstance(value, dict):
        for k, v in value.items():
            if str(k).strip().lower().replace("-", "_") in skip_keys:
                continue
            _collect_strings(v, out, path + (k,), skip_keys)


def _apply(root, path: tuple, value):
    """Set `value` at `path` within `root` and return the (possibly new) root.
    An empty path means `root` itself IS the leaf (the plain-string case) —
    the caller should use the returned value in place of the old root."""
    if not path:
        return value
    cur = root
    for p in path[:-1]:
        cur = cur[p]
    cur[path[-1]] = value
    return root


def _leaves(raw) -> list:
    if isinstance(raw, str):
        return [((), raw)]
    out: list = []
    _collect_strings(raw, out, skip_keys=_METADATA_KEYS)
    return out


def review_and_remediate(raw, source: str,
                         dialog_title: str = "Jarvis Guardian — Review Tool Result") -> dict:
    """Scan a tool result for BOTH sensitive content and PII (skipping
    transport/metadata fields — see _METADATA_KEYS), ask what to do via a
    native dialog that names exactly what was found, then apply the choice.
    Structure-preserving: a dict/list gets each string leaf remediated
    independently, a plain string is remediated directly.

    Returns {outcome, value, found, verdict}:
      outcome 'clean'        nothing found — value is `raw`, unchanged
      outcome 'proceed'      user chose "Proceed Anyway" — value is `raw`, unchanged
      outcome 'remediated'   value is the remediated structure
      outcome 'stop'         user chose Stop, the dialog timed out, or this
                             isn't macOS (no way to ask) — value is None;
                             fail-closed, same policy as a failed prompt
                             remediation elsewhere in this codebase.
    """
    leaves = _leaves(raw)
    texts = [v for _, v in leaves]
    combined = "\n\n".join(t for t in texts if t)[:_MAX_TEXT_CHARS]
    if not combined.strip():
        return {"outcome": "clean", "value": raw, "found": "", "verdict": _inspect.CLEAN}

    res = _server.inspect(combined, chunks=texts)
    if res["verdict"] == _inspect.CLEAN:
        return {"outcome": "clean", "value": raw, "found": "", "verdict": _inspect.CLEAN}

    found = _inspect.describe(res["verdict"], res["sensitive_reason"], res["pii_types"])

    # Identical to how a prompt is asked — see _inspect.ask_remediation. A tool
    # result is just another source of flagged content, so the options offered
    # and the way they are presented must not differ. They used to: this path
    # hardcoded mask_all / mask_and_anonymise, so choosing "anonymise" on a
    # Confluence page MASKED it, while the same choice on a typed prompt
    # correctly anonymised.
    key = hashlib.sha256((combined + found).encode()).hexdigest()[:16]
    choice = _inspect.ask_remediation(
        key, dialog_title, found, res["actions"],
        question="What should happen to this tool result?")

    if choice == "proceed":
        return {"outcome": "proceed", "value": raw, "found": found, "verdict": res["verdict"]}
    if choice not in res["actions"]:
        # 'stop', 'unavailable', or a timeout — never pass unremediated content.
        return {"outcome": "stop", "value": None, "found": found, "verdict": res["verdict"]}

    chosen_action = choice
    out = copy.deepcopy(raw) if not isinstance(raw, str) else raw
    changed = False

    # Remediate the SAME text that was scanned, once, then map the result back
    # onto every leaf.
    #
    # This used to call /guardian/apply per leaf, and each of those re-ran
    # detection on that leaf ALONE. A value that is obvious in full context can
    # be invisible in an isolated fragment, so coverage differed from the scan
    # that raised the finding. Measured on a Confluence result: the body leaf
    # mapped {Ravindra Kulkarni, DOB, Aadhaar, PAN, account}, while the short
    # title leaf "POC Doc — Ravindra Kulkarni onboarding" detected NOTHING and
    # kept the name verbatim — so the page came back anonymised except for the
    # one place the name was most readable. It was also N LLM calls for N
    # leaves (1.4s + 21s in that test) instead of one.
    r = _server.apply_action(chosen_action, combined, source, res["sensitive_reason"])
    mapping = r.get("mapping") or {}

    if r["ok"] and mapping:
        # Longest original first: a short value that is a substring of a longer
        # one would otherwise corrupt it (replacing "Anil" inside
        # "Anil Deshmukh" leaves a spliced value behind).
        for path, value in leaves:
            new_value = value
            for original in sorted(mapping, key=len, reverse=True):
                if original in new_value:
                    new_value = new_value.replace(original, mapping[original])
            if new_value != value:
                out = _apply(out, path, new_value)
                changed = True
    else:
        # Mask-only actions return no mapping (masking is not reversible and
        # has nothing to record), so fall back to remediating each leaf.
        for path, value in leaves:
            rl = _server.apply_action(chosen_action, value, source, res["sensitive_reason"])
            if rl["ok"] and (rl["masked"] or rl["anonymised"]) and rl["content"] != value:
                out = _apply(out, path, rl["content"])
                changed = True

    if not changed:
        # Already flagged once, so an unchanged result is a failure to
        # remediate, NOT proof of safety — same policy as everywhere else.
        return {"outcome": "stop", "value": None, "found": found, "verdict": res["verdict"]}
    return {"outcome": "remediated", "value": out, "found": found, "verdict": res["verdict"]}
