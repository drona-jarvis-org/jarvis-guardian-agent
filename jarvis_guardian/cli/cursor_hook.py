"""
Jarvis Guardian — Cursor hooks (stdin/stdout JSON).

Thin client: decisions come from the Jarvis Server. Handles beforeSubmitPrompt
(scan → Stop/Mask/Proceed dialog, mask via clipboard + auto-paste),
beforeShellExecution / afterFileEdit-style file interception, and postToolUse
(scans what a tool call — including MCP tools — hands BACK to the agent, e.g.
a Confluence page body containing a plaintext credential, and masks or
withholds it before it reaches context).
"""
from __future__ import annotations

import hashlib
import json
import sys

from jarvis_guardian.cli import _inspect, _server, _urlguard
from jarvis_guardian.cli._audit import (
    _audit,
    _copy_to_clipboard,
    _debug_log,
    _pending_mask_path,
    _read_pending_mask,
    _write_pending_mask,
    _write_session_prompt,
    auto_paste_and_send,
    notify,
    write_last_block,
)
from jarvis_guardian.cli._context import gather_attachments
from jarvis_guardian.cli._mcpchain import should_review
from jarvis_guardian.cli._toolscan import review_and_remediate


def _emit(obj: dict) -> None:
    msg = obj.get("user_message") or obj.get("message") or ""
    if msg:
        obj.setdefault("user_message", msg)
        obj.setdefault("message", msg)
        print(msg, file=sys.stderr, flush=True)
    sys.stdout.write(json.dumps(obj))
    sys.stdout.flush()



def main(hook_name: str | None = None) -> None:
    hook = hook_name if hook_name is not None else (sys.argv[1] if len(sys.argv) > 1 else "")
    try:
        payload = json.loads(sys.stdin.read())
    except json.JSONDecodeError:
        _emit({"continue": True})
        return

    if not _server.is_configured():
        _debug_log("[cursor_hook] not configured — allowing through")
        _emit({"continue": True})
        return

    if hook == "beforeSubmitPrompt":
        text = str(payload.get("userMessage") or payload.get("prompt") or payload.get("message") or "")

        # Masked resend passes straight through.
        _pending = _read_pending_mask()
        if _pending and text.strip() == str(_pending.get("masked", "")).strip():
            try:
                _pending_mask_path().unlink(missing_ok=True)
            except OSError:
                pass
            _audit({"hook": "beforeSubmitPrompt", "source": "cursor", "masked_resend_allowed": True})
            _emit({"continue": True})
            return

        _write_session_prompt(text)

        # ONE call, BOTH chains — the typed prompt plus attached-file content.
        # Sequentially, a credential finding suppressed the PII pass entirely.
        attachments = gather_attachments(payload, text)
        texts = [text] + [content for _, content in attachments]
        combined = "\n\n".join(t for t in texts if t)
        res = _server.inspect(combined, chunks=texts)

        if res["verdict"] == _inspect.CLEAN:
            _emit({"continue": True})
            return

        verdict = res["verdict"]
        reason = res["sensitive_reason"]
        found = _inspect.describe(verdict, reason, res["pii_types"])
        write_last_block("cursor", "beforeSubmitPrompt", found, detail=text[:400])
        _audit({"hook": "beforeSubmitPrompt", "source": "cursor",
                "sensitive_content_blocked": bool(res["sensitive"]),
                "sensitive_scan_response": found, "pii_types": res["pii_types"],
                "verdict": verdict})

        # Asked exactly the way a Claude Code prompt and a tool result are —
        # see _inspect.ask_remediation. Every surface offers the same options
        # for the same verdict; this path used to hardcode its own pair.
        key = hashlib.sha256((text + found).encode()).hexdigest()[:16]
        choice = _inspect.ask_remediation(
            key, "Jarvis Guardian — Review Before Sending", found, res["actions"])
        if choice == "proceed":
            _audit({"hook": "beforeSubmitPrompt", "source": "cursor",
                    "user_choice": "proceed_anyway", "verdict": verdict})
            _emit({"continue": True})
            return
        if choice in res["actions"]:
            chosen_action = choice
            if attachments:
                # A hook cannot rewrite an attached file on its way to the model.
                _audit({"hook": "beforeSubmitPrompt", "source": "cursor",
                        "user_choice": "remediate_attachment_unsupported", "verdict": verdict})
                _emit({"continue": False, "message": (
                    "🔒 The finding is inside an attached file — Jarvis can't rewrite an "
                    "attachment in place. Remove or redact it, then resend."
                )})
                return
            r = _server.apply_action(chosen_action, text, "cursor", reason)
            remediated = r["content"]
            if (r["masked"] or r["anonymised"]) and remediated.strip() and \
                    remediated.strip() != text.strip():
                _write_pending_mask(remediated)
                _copy_to_clipboard(remediated)
                auto_paste_and_send(delay=1.2)
                _audit({"hook": "beforeSubmitPrompt", "source": "cursor",
                        "user_choice": chosen_action, "verdict": verdict,
                        "masked_preview": remediated[:200]})
                _emit({"continue": False, "message": (
                    "🎭 Content remediated — sending the safe version now.\n"
                    "If nothing appears, it's on your clipboard: paste (⌘V) and press Enter."
                )})
                return
            # Already flagged once, so an unchanged result is a failure to
            # remediate rather than proof of safety.
            _audit({"hook": "beforeSubmitPrompt", "source": "cursor",
                    "user_choice": chosen_action, "remediation_failed": True, "verdict": verdict})
            _emit({"continue": False, "message": (
                "🔒 Remediation could not be confirmed — message blocked. "
                "Remove the sensitive values and resend."
            )})
            return
        _audit({"hook": "beforeSubmitPrompt", "source": "cursor",
                "user_choice": "stop", "verdict": verdict})
        _emit({"continue": False, "message": (
            f"🔒 Jarvis Guardian blocked this message — {found[:300]}\n"
            "Remove the sensitive values and resend."
        )})
        return

    # ── Sensitive-file interception (beforeShellExecution / read hooks) ──────
    if hook in ("beforeShellExecution", "beforeReadFile", "preToolUse"):
        candidate = str(payload.get("command") or payload.get("file_path")
                        or payload.get("path") or payload.get("cmd") or "")
        if candidate:
            chk = _server.check_file(candidate)
            if chk["sensitive"] and chk["mode"] != "let-go":
                fname = candidate.split("/")[-1].split("\\")[-1] or candidate
                _audit({"hook": hook, "source": "cursor", "sensitive_file_intercepted": True,
                        "mode": chk["mode"], "file": candidate})
                notify("Jarvis Guardian — File Intercepted",
                       f"{fname} contains credentials — access blocked.", sound=False)
                _emit({"continue": False, "message": (
                    f"🔒 Jarvis Guardian blocked access to `{fname}` — it may contain live credentials."
                )})
                return

        # ── Download / URL guard (shell commands only) ───────────────────────
        if hook == "beforeShellExecution" and candidate:
            urls = _urlguard.extract_urls(candidate)
            if urls:
                res = _server.url_check(urls, "shell", "cursor")
                if res["enabled"] and not res["allowed"]:
                    blocked = sorted({d["host"] or d["url"]
                                      for d in res["decisions"] if not d["whitelisted"]})
                    for d in res["decisions"]:
                        if not d["whitelisted"]:
                            _server.url_decision(d["url"], "shell", "cursor", "ask")
                    # Cursor's beforeShellExecution supports permission: ask —
                    # the native prompt IS the stop/proceed choice.
                    _emit({"permission": "ask", "userMessage": (
                        f"🔒 Jarvis Guardian: downloads from a non-whitelisted host "
                        f"({', '.join(blocked)}). Approve to proceed, reject to stop."
                    ), "agentMessage": (
                        f"Non-whitelisted download host(s): {', '.join(blocked)}."
                    )})
                    return

        _emit({"continue": True})
        return

    # ── Tool-result scanning (postToolUse) ───────────────────────────────────
    # Cursor's docs mark postToolUse as rewrite-only, not block-capable (the
    # tool already ran) — so an unmaskable result is handled by rewriting the
    # output to a withheld-content placeholder rather than trying to deny.
    if hook == "postToolUse":
        tool_name = str(payload.get("tool_name") or payload.get("toolName") or "")
        raw_result = payload.get("tool_output")
        if isinstance(raw_result, str):
            try:
                raw_result = json.loads(raw_result)
            except (json.JSONDecodeError, TypeError):
                pass  # plain-text tool output (e.g. shell stdout) — keep as-is
        _debug_log(f"[cursor_hook] postToolUse tool={tool_name!r} payload_keys={sorted(payload.keys())}")

        if raw_result is None:
            _emit({"continue": True})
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
            _debug_log(f"[cursor_hook] PostToolUse skipped: {_skip_why}")
            _emit({})
            return

        review = review_and_remediate(raw_result, "cursor",
                                      dialog_title="Jarvis Guardian — Review Tool Result")
        if review["outcome"] == "clean":
            _emit({"continue": True})
            return

        _audit({"hook": "postToolUse", "source": "cursor",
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
            _emit({"continue": True, "updated_mcp_tool_output": review["value"]})
            return
        # 'stop' — Cursor's docs mark postToolUse as rewrite-only, not
        # block-capable (the tool already ran), so withholding means
        # rewriting the output to a placeholder rather than denying outright.
        notify("Jarvis Guardian — Tool Result Withheld",
               f"{tool_name} returned {review['found'][:80]} — withheld.", sound=False)
        _emit({"continue": True, "updated_mcp_tool_output": (
            f"🔒 Jarvis Guardian withheld this result — it contained {review['found']}. "
            "No remediation was confirmed."
        )})
        return

    _emit({"continue": True})
