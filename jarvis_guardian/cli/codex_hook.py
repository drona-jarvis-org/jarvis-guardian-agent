"""
Jarvis Guardian — OpenAI Codex CLI hooks (stdin/stdout JSON).

Thin client: decisions come from the Jarvis Server. Handles preShellExec
(scan command → Stop/Mask/Proceed; mask rewrites the command in-flight via
modifiedCommand), preFileWrite / preToolCall file interception, and
PostToolUse (scans what a tool call — including MCP tools — hands BACK to
the model, e.g. a Confluence page body containing a plaintext credential).

PostToolUse caveat: Codex's hook docs describe an `updatedMCPToolOutput`
field for rewriting a tool's result in place, but as of this writing the
docs themselves note it is "parsed but not supported yet". The mechanism
that IS documented as working is substitution via `decision: "block"` +
`reason` — Codex "records the feedback, replaces the tool result with
that feedback, and continues the model from the hook-provided message."
So masking here rides on that block/reason substitution, not a dedicated
rewrite field. This is the one integration point in Guardian that hasn't
been verified against a real Codex CLI install (not available in this
environment) — treat it as needing a real-device check before fully
trusting it.
"""
from __future__ import annotations

import hashlib
import json
import sys

from jarvis_guardian.cli import _inspect, _server, _urlguard
from jarvis_guardian.cli._audit import (
    _audit,
    _debug_log,
    notify,
    show_block_dialog_once,
    write_last_block,
)
from jarvis_guardian.cli._mcpchain import should_review
from jarvis_guardian.cli._toolscan import review_and_remediate


def _emit(obj: dict) -> None:
    if obj.get("decision") == "block":
        msg = obj.get("reason") or ""
        if msg:
            print(f"[jarvis-guardian] {msg.splitlines()[0][:200]}", file=sys.stderr, flush=True)
    sys.stdout.write(json.dumps(obj))
    sys.stdout.flush()


def _handle_cmd_urls(cmd: str) -> bool:
    """Download/URL guard for a Codex command. Codex has no native 'ask', so
    reuse the stop/proceed dialog. Returns True if a response was emitted."""
    urls = _urlguard.extract_urls(cmd)
    if not urls:
        return False
    res = _server.url_check(urls, "shell", "codex_cli")
    if not res["enabled"] or res["allowed"]:
        return False
    non_wl = [d for d in res["decisions"] if not d["whitelisted"]]
    hosts = sorted({d["host"] or d["url"] for d in non_wl})
    for d in non_wl:
        _server.url_decision(d["url"], "shell", "codex_cli", "ask")
    key = hashlib.sha256((cmd + "url").encode()).hexdigest()[:16]
    choice = show_block_dialog_once(
        key, "Jarvis Guardian — Download Guard",
        f"This command downloads from a non-whitelisted host ({', '.join(hosts)}).\n\n"
        "Proceed downloads it; Stop cancels.\n\nChoose an action:",
       
    )
    action = "proceed" if choice in ("proceed", "mask") else "stop"
    for d in non_wl:
        _server.url_decision(d["url"], "shell", "codex_cli", action)
    if action == "proceed":
        _emit({})
        return True
    _emit({"decision": "block", "reason":
           f"🔒 Jarvis Guardian stopped this command — non-whitelisted download ({', '.join(hosts)})."})
    sys.exit(2)



def main(hook_name: str | None = None) -> None:
    hook = hook_name if hook_name is not None else (sys.argv[1] if len(sys.argv) > 1 else "")
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        _emit({})
        return

    if not _server.is_configured():
        _debug_log("[codex_hook] not configured — allowing through")
        _emit({})
        return

    if hook == "preShellExec":
        cmd = str(payload.get("command") or payload.get("cmd") or "")

        # Sensitive-file command interception first.
        if cmd:
            chk = _server.check_file(cmd)
            if chk["sensitive"] and chk["mode"] != "let-go":
                _audit({"hook": "preShellExec", "source": "codex_cli",
                        "sensitive_cmd_intercepted": True, "file": cmd[:200]})
                _emit({"decision": "block", "reason":
                       "🔒 Jarvis Guardian blocked this command — it would expose credential files."})
                sys.exit(2)

        # ONE call, BOTH chains. A shell command can carry a secret (an inline
        # token) or PII (an id in a query string) — or both — so the credential
        # scan must not short-circuit the PII one.
        res = _server.inspect(cmd)
        if res["verdict"] == _inspect.CLEAN:
            if _handle_cmd_urls(cmd):
                return
            _emit({})
            return

        verdict = res["verdict"]
        reason = res["sensitive_reason"]
        found = _inspect.describe(verdict, reason, res["pii_types"])
        write_last_block("codex_cli", "preShellExec", found, detail=cmd[:400])
        _audit({"hook": "preShellExec", "source": "codex_cli",
                "sensitive_content_blocked": bool(res["sensitive"]),
                "sensitive_scan_response": found, "pii_types": res["pii_types"],
                "verdict": verdict})

        # Asked exactly the way a prompt and a tool result are — see
        # _inspect.ask_remediation. A shell command is another source of the
        # same question; this path used to hardcode its own pair of options.
        key = hashlib.sha256(cmd.encode()).hexdigest()[:16]
        choice = _inspect.ask_remediation(
            key, "Jarvis Guardian — Review Before Running", found, res["actions"],
            question="What should happen before this command runs?")
        if choice == "proceed":
            _audit({"hook": "preShellExec", "source": "codex_cli",
                    "user_choice": "proceed_anyway", "verdict": verdict})
            _emit({})
            return
        if choice in res["actions"]:
            chosen_action = choice
            # Codex supports modifiedCommand → seamless in-flight rewrite, no paste.
            r = _server.apply_action(chosen_action, cmd, "codex_cli", reason)
            remediated = r["content"]
            if (r["masked"] or r["anonymised"]) and remediated.strip() and \
                    remediated.strip() != cmd.strip():
                _audit({"hook": "preShellExec", "source": "codex_cli",
                        "user_choice": chosen_action, "verdict": verdict,
                        "masked_preview": remediated[:200]})
                _emit({"decision": "allow", "modifiedCommand": remediated})
                return
            _audit({"hook": "preShellExec", "source": "codex_cli",
                    "user_choice": chosen_action, "remediation_failed": True, "verdict": verdict})
            _emit({"decision": "block", "reason":
                   "🔒 Remediation could not be confirmed — command blocked. "
                   "Remove the sensitive values and retry."})
            sys.exit(2)
        _audit({"hook": "preShellExec", "source": "codex_cli",
                "user_choice": "stop", "verdict": verdict})
        _emit({"decision": "block", "reason":
               f"🔒 Jarvis Guardian blocked this command — {found[:300]}"})
        sys.exit(2)

    if hook in ("preFileWrite", "preToolCall"):
        candidate = str(payload.get("file_path") or payload.get("path") or "")
        if candidate:
            chk = _server.check_file(candidate)
            if chk["sensitive"] and chk["mode"] != "let-go":
                _audit({"hook": hook, "source": "codex_cli", "sensitive_file_intercepted": True, "file": candidate})
                _emit({"decision": "block", "reason":
                       "🔒 Jarvis Guardian blocked access to a credential file."})
                sys.exit(2)
        _emit({})
        return

    if hook == "PostToolUse":
        tool_name = str(payload.get("tool_name") or "")
        raw_result = payload.get("tool_response")
        _debug_log(f"[codex_hook] PostToolUse tool={tool_name!r} payload_keys={sorted(payload.keys())}")

        if raw_result is None:
            _emit({})
            return

        # Scan BOTH chains, ask what to do, apply the choice — see
        # _toolscan.review_and_remediate's docstring for why this replaced
        # the old silent auto-mask/auto-redact behaviour, and why tool-call
        # plumbing (an MCP envelope's own URL, an embedded auth token) is
        # excluded from the scan entirely rather than remediated.
        # A single MCP read is a chain of calls -- list, search, open, page --
        # and only the last carries the document. Reviewing every link puts
        # dialogs about cursors and acks in front of the user, which is how
        # people learn to click through the one that mattered. Skipped only
        # when there is nothing substantive left after plumbing, or when the
        # identical text was already reviewed -- never new content.
        _review_it, _skip_why = should_review(raw_result, tool_name=tool_name)
        if not _review_it:
            _debug_log(f"[codex_hook] PostToolUse skipped: {_skip_why}")
            _emit({})
            return

        review = review_and_remediate(raw_result, "codex_cli",
                                      dialog_title="Jarvis Guardian — Review Tool Result")
        if review["outcome"] == "clean":
            _emit({"continue": True})
            return

        _audit({"hook": "PostToolUse", "source": "codex_cli",
                "tool_name": tool_name, "user_choice": review["outcome"],
                "sensitive_scan_response": review["found"], "verdict": review["verdict"]})

        if review["outcome"] == "proceed":
            notify("Jarvis Guardian — Sent As-Is",
                   f"{tool_name} result sent unremediated (user chose Proceed Anyway).", sound=False)
            _emit({"continue": True})
            return
        if review["outcome"] == "remediated":
            notify("Jarvis Guardian — Tool Result Remediated",
                   f"{review['found'][:80]} — remediated in {tool_name} result.", sound=False)
            current = review["value"]
            result_text = current if isinstance(current, str) else json.dumps(current, ensure_ascii=False)
            # See module docstring: substitution rides on decision:block + reason
            # because updatedMCPToolOutput isn't functional yet per Codex's docs.
            # Write directly (not via _emit) — this isn't a real block, so it
            # shouldn't echo the rewritten payload to stderr like an error would.
            sys.stdout.write(json.dumps({"decision": "block", "reason": result_text}))
            sys.stdout.flush()
            return
        # 'stop' — user chose Stop, the dialog timed out, or there was no way
        # to ask (non-macOS) — never let unremediated content through.
        notify("Jarvis Guardian — Tool Result Withheld",
               f"{tool_name} returned {review['found'][:80]} — withheld.", sound=False)
        _emit({"decision": "block", "reason": (
            f"🔒 Jarvis Guardian withheld the result of `{tool_name}` — it contained "
            f"{review['found']}. No remediation was confirmed."
        )})
        sys.exit(2)

    _emit({})
