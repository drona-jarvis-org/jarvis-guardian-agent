"""
Jarvis Guardian — Claude Code hooks (stdin/stdout JSON).

Thin client: all block/mask/check-file decisions come from the Jarvis Server.
Handles UserPromptSubmit (content scan → native alert dialog, same mechanism
Cursor/Codex and tool-result review already use), PreToolUse (sensitive-file
interception), and PostToolUse (scans what a tool call — including MCP tools —
hands BACK to the model, e.g. a Confluence page body containing a plaintext
credential, and masks or blocks it before it reaches context).

Why a synchronous dialog instead of block+reply: UserPromptSubmit blocks
synchronously while the hook process runs, so show_block_dialog_once() can
show the native macOS alert and get an answer within the SAME invocation —
no need to erase the prompt and wait for the user's next message to carry the
answer. If the choice is a remediation, the remediated content is injected via
hookSpecificOutput.additionalContext on an ALLOW response (the one field that
IS added to context) in the same turn. Non-macOS or a dialog timeout has no
way to ask, so it fails closed (Stop) — same policy as everywhere else in this
client.

Mask still also registers with the Jarvis masking gateway when active
(`jarvis-guardian --enable-gateway`), so the same secret recurring later in
conversation history stays masked automatically without asking again.
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

from jarvis_guardian.cli import _inspect, _pii, _server, _urlguard
from jarvis_guardian.cli._context import gather_attachments
from jarvis_guardian.cli._toolscan import review_and_remediate
from jarvis_guardian.cli._audit import (
    _audit,
    _clear_pending_decision,
    _debug_log,
    _read_pending_decision,
    _record_pending_urls,
    _sweep_pending_urls,
    _take_pending_urls,
    _write_pending_decision,
    _write_session_prompt,
    choose_action_once,
    notify,
    show_block_dialog_once,
    write_last_block,
)
import hashlib

_READ_TOOLS = {"read", "readfile", "read_file", "view", "cat", "open",
               "get_file_contents", "file_read", "viewfile"}

# The exact PostToolUse input field name for the tool's result isn't nailed
# down across all doc revisions we found — check every plausible key rather
# than assume one. _debug_log below records payload_keys on first run so a
# real invocation confirms which one Claude Code actually sends.
_TOOL_RESULT_KEYS = ("tool_response", "tool_result", "tool_output", "response", "result")


def _extract_tool_result(payload: dict):
    for key in _TOOL_RESULT_KEYS:
        if key in payload:
            return payload[key]
    return None


def _emit(obj: dict) -> None:
    if obj.get("decision") == "block":
        msg = obj.get("reason") or ""
        if msg:
            print(f"[jarvis-guardian] {msg.splitlines()[0][:200]}", file=sys.stderr, flush=True)
    sys.stdout.write(json.dumps(obj))
    sys.stdout.flush()


def _block(reason: str) -> None:
    _emit({"decision": "block", "reason": reason})
    sys.exit(2)


def _emit_allow_with_notice(notice: str) -> None:
    """Allow the prompt through, but inject a system-level note so Claude
    itself confirms in its own reply that masking happened. A blocked prompt
    is fully erased from context — additionalContext on an allow response is
    the only way to hand Claude the (remediated) content after a Stop→answer
    round trip inside the same hook invocation."""
    _emit({"hookSpecificOutput": {"hookEventName": "UserPromptSubmit", "additionalContext": notice}})





def _handle_inspect_reply(choice: str, pending: dict) -> None:
    """Carry out the user's answer to a combined-verdict block.

    The content reaches Claude via additionalContext because a blocked prompt
    (and anything typed before it) is already erased from context — Claude has
    no memory of it to act on otherwise.

    Remediation runs server-side via /guardian/apply, so mask-then-anonymise
    ordering lives in one place rather than being re-derived per hook.
    """
    verdict = pending.get("verdict", "sensitive")
    user_prompt = pending.get("user_prompt", "")
    attachments = pending.get("attachments") or []
    reason = pending.get("reason", "")
    pii_types = pending.get("pii_types") or []
    found = _inspect.describe(verdict, reason, pii_types)

    if choice in ("cancel", "edit"):
        _audit({"hook": "UserPromptSubmit", "source": "claude_code",
                "user_choice": choice, "verdict": verdict,
                "sensitive_scan_response": found, "pii_types": pii_types})
        _block("🔒 Cancelled — nothing was sent." if choice == "cancel"
               else "🔒 Edit your message and resend — nothing was sent.")
        return

    if choice == "proceed":
        _audit({"hook": "UserPromptSubmit", "source": "claude_code",
                "user_choice": "proceed_anyway", "verdict": verdict,
                "sensitive_scan_response": found, "pii_types": pii_types})
        note = f"SYSTEM NOTE (not from the user): The user's actual request was:\n{user_prompt}\n\n"
        for a in attachments:
            note += f"Attached file {a['label']} content:\n{a['content']}\n\n"
        note += "Respond to this request."
        _emit_allow_with_notice(note)
        return

    # ── mask / anonymise / mask_all / mask_and_anonymise ─────────────────────
    # Remediate each text separately so an attachment's transformed content can
    # still be labelled with its filename in the note.
    texts = [user_prompt] + [a["content"] for a in attachments]
    out_texts, ok, any_change = [], True, False
    for t in texts:
        if not t:
            out_texts.append(t)
            continue
        r = _server.apply_action(choice, t, "claude_code", reason)
        ok = ok and r["reachable"] and r["backend_ok"]
        if r["masked"] or r["anonymised"]:
            any_change = True
        out_texts.append(r["content"])

    if not any_change or not ok:
        # This content was already flagged once, so an unchanged result is a
        # failure to remediate, NOT proof of safety. Refuse to send it.
        _audit({"hook": "UserPromptSubmit", "source": "claude_code",
                "user_choice": choice, "remediation_failed": True,
                "verdict": verdict, "sensitive_scan_response": found,
                "pii_types": pii_types})
        _block(
            f"🔒 Jarvis Guardian could not confirm the content was remediated ({choice}) — "
            "blocked to avoid sending it unprotected.\n\n"
            "Remove or redact it manually, then resend."
        )
        return

    _audit({"hook": "UserPromptSubmit", "source": "claude_code",
            "user_choice": choice, "verdict": verdict,
            "sensitive_scan_response": found, "pii_types": pii_types,
            "masked_preview": out_texts[0][:200]})
    label = {"mask": "masked", "anonymise": "anonymised", "mask_all": "masked",
             "mask_and_anonymise": "masked and anonymised"}.get(choice, "remediated")
    notify("Jarvis Guardian — Protected", f"Content {label} before sending.", sound=False)

    note = ("SYSTEM NOTE (not from the user): The user's actual request, "
            f"{label} by Jarvis Guardian, was:\n{out_texts[0]}\n\n")
    for a, transformed in zip(attachments, out_texts[1:]):
        note += f"Attached file {a['label']} content ({label}):\n{transformed}\n\n"
    note += (
        "Respond to this request. Add a short one-line note at the end of your reply "
        f"confirming the content was {label}, e.g. "
        f"'🔒 Jarvis Guardian {label} the content before sending.'"
    )

    # Anonymised values are restored ONLY on the gateway's response path — no
    # hook sees a model reply's text in time to rewrite it. With the gateway
    # off (or enabled after this window launched), the pseudonyms above are
    # what comes back, permanently. Say so in the turn: a desktop banner is
    # easy to miss, and silence here reads as "de-anonymisation is broken"
    # rather than "restoration was never in the path".
    if choice in ("anonymise", "mask_and_anonymise") and not _server.deanonymisation_will_happen():
        _audit({"hook": "UserPromptSubmit", "source": "claude_code",
                "user_choice": choice, "verdict": verdict,
                "deanonymisation_unavailable": True})
        note += (
            "\n\nALSO TELL THE USER, verbatim: 'Note: the masking gateway is not active for "
            "this window, so the pseudonyms above will NOT be restored to the real values in "
            "this reply. Run: jarvis-guardian --enable-gateway, then restart your IDE.'"
        )

    _emit_allow_with_notice(note)


def _cmd_hash(command: str) -> str:
    return hashlib.sha256(command.encode()).hexdigest()[:16]


def _handle_command_urls(tool_name: str, command: str) -> bool:
    """Download/URL guard for a shell command. Returns True if the hook has
    emitted a response (caller should return), False to continue.

    Non-whitelisted host → native permission prompt (permissionDecision
    'ask' = the user's stop/proceed), logged as 'ask' with a marker so the
    matching PostToolUse can log 'proceed'. All-whitelisted → allow silently
    (server already logged the allows)."""
    # Log any earlier prompts the user let expire without running → 'stop'.
    for stale in _sweep_pending_urls():
        for u in stale.get("urls", []):
            _server.url_decision(u, stale.get("tool", ""), "claude_code", "stop")

    urls = _urlguard.extract_urls(command)
    if not urls:
        return False
    res = _server.url_check(urls, tool_name, "claude_code")
    if not res["enabled"] or res["allowed"]:
        return False

    blocked_hosts = [d["host"] or d["url"] for d in res["decisions"] if not d["whitelisted"]]
    for d in res["decisions"]:
        if not d["whitelisted"]:
            _server.url_decision(d["url"], tool_name, "claude_code", "ask")
    _record_pending_urls(_cmd_hash(command),
                         [d["url"] for d in res["decisions"] if not d["whitelisted"]], tool_name)

    hosts_str = ", ".join(sorted(set(blocked_hosts)))
    _emit({"hookSpecificOutput": {
        "hookEventName": "PreToolUse",
        "permissionDecision": "ask",
        "permissionDecisionReason": (
            f"🔒 Jarvis Guardian: this command downloads from a non-whitelisted host "
            f"({hosts_str}). Approve to proceed, or reject to stop. "
            "Whitelist it on the Jarvis Server to skip this next time."
        ),
    }})
    return True


def _write_masked_temp(original_path: str, masked_content: str) -> str | None:
    try:
        suffix = Path(original_path).suffix or ".txt"
        fd, tmp = tempfile.mkstemp(prefix="jg_masked_", suffix=suffix)
        with open(fd, "w", encoding="utf-8") as fh:
            fh.write(masked_content)
        return tmp
    except OSError:
        return None


def main(hook_name: str | None = None) -> None:
    hook = hook_name if hook_name is not None else (sys.argv[1] if len(sys.argv) > 1 else "")
    try:
        payload = json.load(sys.stdin)
    except json.JSONDecodeError:
        _emit({})
        return

    # Not configured → cannot scan; allow through (fail-open).
    if not _server.is_configured():
        _debug_log("[claude_hook] not configured — allowing through")
        _emit({})
        return

    if hook == "UserPromptSubmit":
        text = str(payload.get("prompt") or payload.get("message") or "")

        # Is this message the answer to a numbered menu we put up last turn?
        # (Only reachable when the native dialog was unavailable — see below.)
        pending = _read_pending_decision()
        if pending:
            choice = _inspect.parse_choice(text, pending.get("actions") or [])
            _clear_pending_decision()
            if choice:
                _handle_inspect_reply(choice, pending)
                return
            # Not an answer — treat it as a brand new prompt and fall through,
            # rather than forcing a menu reading onto unrelated text.

        _write_session_prompt(text)

        # ONE call, BOTH chains. The typed prompt plus every attached file
        # (@mentions resolved from disk + payload attachments) go in together,
        # so a secret in the prompt and PII in an attachment produce a single
        # combined verdict instead of two sequential ones where the first hides
        # the second.
        attachments = gather_attachments(payload, text)
        texts = [text] + [content for _, content in attachments]
        combined = "\n\n".join(t for t in texts if t)
        res = _server.inspect(combined, chunks=texts)

        if res["verdict"] == _inspect.CLEAN:
            if not res["backend_ok"]:
                _debug_log("[claude_hook] inspect backend degraded — allowing (fail-open)")
            _emit({})
            return

        found = _inspect.describe(res["verdict"], res["sensitive_reason"], res["pii_types"])
        _debug_log(f"[claude_hook] inspect verdict={res['verdict']} found={found}")

        # Gateway routed + PII only: the gateway can substitute on the wire and
        # restore originals in the reply, so anonymise seamlessly without asking.
        if res["verdict"] == _inspect.PII and _server.request_routed_through_gateway():
            r = _pii.anonymize_texts(texts, "claude_code")
            if r["success"]:
                notify("Jarvis Guardian — PII Anonymised",
                       f"{len(r['mapping'])} value(s) anonymised on the wire.", sound=False)
                _emit({})
                return
            # fall through to the menu if it couldn't be confirmed

        write_last_block("claude_code", "UserPromptSubmit", found, detail=text[:400])
        _audit({"hook": "UserPromptSubmit", "source": "claude_code",
                "sensitive_content_blocked": bool(res["sensitive"]),
                "sensitive_scan_response": found,
                "pii_types": res["pii_types"], "verdict": res["verdict"],
                "detected_in": "prompt+attachments" if attachments else "prompt"})

        pending = {
            "verdict": res["verdict"],
            "actions": res["actions"],
            "user_prompt": text,
            "attachments": [{"label": label, "content": content} for label, content in attachments],
            "reason": res["sensitive_reason"],
            "pii_types": res["pii_types"],
        }

        # Shared with Cursor, Codex and tool-result review — see
        # _inspect.ask_remediation. Keeping this inline is how the surfaces
        # drifted apart in the first place.
        key = hashlib.sha256(combined.encode()).hexdigest()[:16]
        choice = _inspect.ask_remediation(
            key, "Jarvis Guardian — Review Before Sending", found, res["actions"])

        if choice == "proceed":
            _handle_inspect_reply("proceed", pending)
            return
        if choice in pending["actions"]:
            _handle_inspect_reply(choice, pending)
            return
        if choice == "unavailable":
            # No GUI to draw the dialog (non-macOS, headless, Accessibility
            # refused). Ask in text instead of dead-ending: block with a
            # NUMBERED menu and remember what was blocked, so the next message
            # ("2") carries the answer. Still fail-closed — nothing is sent
            # until a choice actually arrives.
            _write_pending_decision(pending)
            _debug_log("[claude_hook] dialog unavailable — falling back to numbered reply menu")
            _block(_inspect.numbered_menu(res["verdict"], res["actions"],
                                          res["sensitive_reason"], res["pii_types"]))
            return
        # 'stop' — the user chose Stop, or the dialog timed out.
        _handle_inspect_reply("cancel", pending)
        return

    if hook == "PreToolUse":
        tool_name = str(payload.get("tool_name") or payload.get("toolName") or "")
        tool_input = payload.get("tool_input") or payload.get("toolInput") or {}
        fp = str(tool_input.get("file_path") or tool_input.get("path") or tool_input.get("command") or "")
        is_bash = tool_name.lower() == "bash"
        candidate = fp  # for bash this is the command; else the file path

        if (tool_name.lower() in _READ_TOOLS or is_bash) and candidate:
            chk = _server.check_file(candidate)
            if chk["sensitive"]:
                mode = chk["mode"]
                fname = candidate.split("/")[-1].split("\\")[-1] or candidate
                _audit({"hook": "PreToolUse", "source": "claude_code",
                        "sensitive_file_intercepted": True, "mode": mode, "file": candidate})
                if mode == "let-go":
                    _emit({})
                    return
                if mode == "mask-send" and not is_bash:
                    try:
                        content = Path(fp).read_text(encoding="utf-8", errors="replace")
                    except OSError:
                        content = ""
                    masked = _server.mask(content)["masked"] if content else ""
                    tmp = _write_masked_temp(fp, masked) if masked else None
                    if tmp:
                        new_input = dict(tool_input)
                        new_input["file_path"] = tmp
                        new_input.pop("path", None)
                        _audit({"hook": "PreToolUse", "source": "claude_code", "mask_send": True, "file": candidate})
                        _emit({"toolInput": new_input})
                        return
                # block (default) or mask-send fallback / bash command
                notify("Jarvis Guardian — File Intercepted",
                       f"{fname} contains credentials — access blocked.", sound=False)
                _block(
                    f"🔒 Jarvis Guardian blocked access to `{fname}` — it may contain live "
                    "credentials and was not shared with the model."
                )
                return

        # Download / URL guard for shell commands (curl/wget/git + pkg managers).
        if is_bash and candidate and _handle_command_urls(tool_name, candidate):
            return

        _emit({})
        return

    if hook == "PostToolUse":
        tool_name = str(payload.get("tool_name") or payload.get("toolName") or "")
        # URL guard: a bash command reaching PostToolUse means an earlier
        # non-whitelisted "ask" was approved — log those URLs as 'proceed'.
        if tool_name.lower() == "bash":
            tool_input = payload.get("tool_input") or payload.get("toolInput") or {}
            command = str(tool_input.get("command") or "")
            if command:
                marker = _take_pending_urls(_cmd_hash(command))
                if marker:
                    for u in marker.get("urls", []):
                        _server.url_decision(u, marker.get("tool", "Bash"), "claude_code", "proceed")
        raw_result = _extract_tool_result(payload)
        _debug_log(f"[claude_hook] PostToolUse tool={tool_name!r} payload_keys={sorted(payload.keys())}")

        if raw_result is None:
            _emit({})
            return

        # Scan BOTH chains, ask what to do, apply the choice — see
        # _toolscan.review_and_remediate's docstring for why this replaced
        # the old silent auto-mask/auto-anonymise-or-redact behaviour, and
        # why tool-call plumbing (an MCP envelope's own URL, an embedded auth
        # token) is excluded from the scan entirely rather than remediated.
        review = review_and_remediate(raw_result, "claude_code",
                                      dialog_title="Jarvis Guardian — Review Tool Result")
        if review["outcome"] == "clean":
            _emit({})
            return

        _debug_log(f"[claude_hook] tool-result review verdict={review['verdict']} "
                   f"outcome={review['outcome']} found={review['found']}")
        _audit({"hook": "PostToolUse", "source": "claude_code",
                "tool_name": tool_name, "user_choice": review["outcome"],
                "sensitive_scan_response": review["found"], "verdict": review["verdict"]})

        if review["outcome"] == "proceed":
            notify("Jarvis Guardian — Sent As-Is",
                   f"{tool_name} result sent unremediated (user chose Proceed Anyway).", sound=False)
            _emit({})
            return
        if review["outcome"] == "remediated":
            notify("Jarvis Guardian — Tool Result Remediated",
                   f"{review['found'][:80]} — remediated in {tool_name} result.", sound=False)
            _emit({"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                          "updatedToolOutput": review["value"]}})
            return
        # 'stop' — user chose Stop, the dialog timed out, or there was no way
        # to ask (non-macOS) — never let unremediated content through.
        notify("Jarvis Guardian — Tool Result Withheld",
               f"{tool_name} returned {review['found'][:80]} — withheld.", sound=False)
        _block(
            f"🔒 Jarvis Guardian withheld the result of `{tool_name}` — it contained "
            f"{review['found']}.\n\nNo remediation was confirmed."
        )
        return

    _emit({})
