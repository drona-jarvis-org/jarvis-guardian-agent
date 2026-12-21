"""
Combined inspection — one verdict for both chains, one dialog for the user.

Before this, a hook called /guardian/scan and then, only if that came back
clean, /pii/scan. Two consequences, both observed in the field:

- A `blocked` credential verdict short-circuited the PII pass entirely. A
  Confluence page and an onboarding document — both full of Aadhaar, PAN, card
  and bank data — were blocked by the chain that has no vocabulary for those,
  and never reached the chain that could have anonymised them. The only
  remediation offered came from the stage that could not read the content.
- The user saw two different menus with a `mask` option that meant different
  things in each ('mask' meant anonymise in the PII menu), which is impossible
  to reason about when a document trips both.

Now one /guardian/inspect call runs both chains server-side (concurrently) and
returns a single verdict; each hook turns that into a native alert dialog
(see _audit.show_block_dialog_once) offering:

    clean      -> nothing to ask; proceed
    sensitive  -> Stop | Mask & Proceed      | Proceed Anyway
    pii        -> Stop | Anonymise & Proceed | Proceed Anyway
    both       -> Stop | Mask & Send         | Anonymise

`both` deliberately does not offer a remediation that touches only ONE
category — every choice it offers masks the secret(s) no matter what, so
neither option can ship a live credential, and it never offers an
unremediated send either — see show_block_dialog's docstring for why that
frees up the third button for a second remediation instead of Proceed Anyway.
They differ only in what happens to the PII:

    Mask & Send   secret(s) masked AND personal data masked      (action: mask_all)
    Anonymise     secret(s) masked AND personal data anonymised  (action: mask_and_anonymise)
"""
from __future__ import annotations

CLEAN, SENSITIVE, PII, BOTH = "clean", "sensitive", "pii", "both"


# ── Numbered reply menu (used when the native dialog cannot be shown) ────────
# The dialog is the normal path. This is the fallback for a client with no GUI
# to draw it — non-macOS, a headless session, a refused Accessibility prompt.
# Before this, that case simply blocked with no way to answer.
#
# Options are NUMBERED because the answer has to be TYPED here: "1" is quicker
# and less error-prone than spelling "mask & send", and it removes the
# ambiguity that made the old word-based menu need verdict-scoped parsing —
# "mask" meant different things on different verdicts, a digit means one thing.
# The word is still accepted for anyone who prefers it.

_ACTION_LABEL = {
    "proceed":            ("send as-is", "nothing is removed"),
    "mask":               ("mask & send", "replace the secret(s) with [MASKED]"),
    "anonymise":          ("anonymise & send", "replace personal data with realistic pseudonyms"),
    "mask_all":           ("mask & send", "mask BOTH the secret(s) AND the personal data"),
    "mask_and_anonymise": ("anonymise & send", "mask the secret(s), pseudonymise the personal data"),
    "cancel":             ("cancel", "send nothing, drop this message"),
    "edit":               ("edit", "send nothing, so you can edit and resend"),
}

# Longest-first so "anonymise" is tried before "anon", and the multi-word
# spellings before their prefixes.
_ACTION_WORDS = {
    "proceed":            ("proceed", "send as-is", "as-is", "asis", "send", "p"),
    "mask":               ("mask & send", "mask and send", "mask", "m"),
    "anonymise":          ("anonymise & send", "anonymise", "anonymize", "anon", "a"),
    "mask_all":           ("mask & send", "mask and send", "mask all", "maskall", "mask", "m"),
    "mask_and_anonymise": ("anonymise & send", "mask and anonymise", "anonymise", "anonymize", "anon", "a"),
    "cancel":             ("cancel", "stop", "no", "c"),
    "edit":               ("edit", "e"),
}

_ORDER = ["proceed", "mask", "anonymise", "mask_all", "mask_and_anonymise", "cancel", "edit"]


def offered(actions: list[str]) -> list[str]:
    """The actions this verdict offers, in a stable display order."""
    return [a for a in _ORDER if a in actions]


def numbered_menu(verdict: str, actions: list[str], sensitive_reason: str = "",
                  pii_types: list[str] | None = None) -> str:
    """The block message: what was found, then numbered choices to reply with."""
    found = describe(verdict, sensitive_reason, pii_types)
    head = f"🔒 Jarvis Guardian blocked this — {found}."
    if verdict in (SENSITIVE, BOTH) and sensitive_reason.strip():
        head += f"\n\nSensitive: {sensitive_reason.strip()}"

    lines = []
    for i, action in enumerate(offered(actions), start=1):
        label, help_text = _ACTION_LABEL[action]
        lines.append(f"  {i}. {label} — {help_text}")

    return (f"{head}\n\nReply with the NUMBER of your choice:\n" + "\n".join(lines) +
            "\n\n(Or just edit your message and resend.)")


def parse_choice(reply: str, actions: list[str]) -> str | None:
    """Map a typed reply to one of `actions`, or None if it isn't an answer.

    Accepts the number shown in numbered_menu(), or the action's word. Matching
    is scoped to what THIS verdict actually offered, so a shared spelling
    ("mask" on a `sensitive` verdict vs a `both` verdict) resolves to the
    action that was really on the menu rather than by table order.
    """
    r = (reply or "").strip().lower().strip("`*.() ")
    if not r:
        return None
    choices = offered(actions)

    if r.isdigit():
        idx = int(r) - 1
        return choices[idx] if 0 <= idx < len(choices) else None

    for action in choices:
        if r in _ACTION_WORDS.get(action, ()):
            return action
    return None


# ── One way to ask, for every surface ────────────────────────────────────────
# Prompts, attached files, shell commands, tool results and connector responses
# are different SOURCES of the same question: "this content was flagged — what
# should happen to it?" Each hook used to answer that itself, and they drifted:
# the prompt path was fixed to offer a pure `anonymise` on a BOTH verdict while
# tool results, Cursor and Codex still hardcoded mask_all/mask_and_anonymise.
# So the identical Confluence paragraph came back MASKED after the user chose
# anonymise, exactly the bug that had just been fixed one surface over.
#
# ask_remediation is now the only place that decides how to ask and what to
# offer. Add a surface, call this; the options follow the server's `actions`
# for the verdict, so nothing has to be kept in sync by hand.

_REMEDIATION_ORDER = ["anonymise", "mask", "mask_and_anonymise", "mask_all"]


def ask_remediation(key: str, title: str, found: str, actions: list[str],
                    question: str = "What should happen before this is sent?") -> str:
    """Ask which remediation to apply to flagged content.

    Returns an action name from `actions`, or 'proceed' / 'stop' /
    'unavailable' (no way to ask — the caller must fail closed, never treat it
    as consent).

    One remediation on offer -> the three-button dialog (Stop / it / Proceed
    Anyway). More than one -> a list chooser, because `display dialog` caps at
    three buttons and squeezing three remediations into it is what forced
    "anonymise" to mean mask-then-anonymise.
    """
    from jarvis_guardian.cli._audit import choose_action_once, show_block_dialog_once

    offered = [a for a in _REMEDIATION_ORDER if a in actions]
    if not offered:
        return "stop"

    if len(offered) == 1:
        action = offered[0]
        label = {"mask": "Mask & Proceed", "anonymise": "Anonymise & Proceed",
                 "mask_and_anonymise": "Mask & Anonymise",
                 "mask_all": "Mask Everything"}[action]
        raw = show_block_dialog_once(key, title, f"{found[:220]}\n\nChoose an action:",
                                     action_label=label)
        return action if raw == "mask" else raw

    options = [(a, _ACTION_LABEL[a][0] + " — " + _ACTION_LABEL[a][1]) for a in offered]
    if "proceed" in actions:
        options.append(("proceed", "send as-is — nothing is removed"))
    return choose_action_once(key, title, f"{found[:200]}\n\n{question}", options)


def describe(verdict: str, sensitive_reason: str = "", pii_types: list[str] | None = None) -> str:
    """One line naming what was found, for the dialog message and the audit log."""
    types = ", ".join(pii_types or []) or "personal data"
    if verdict == BOTH:
        return f"sensitive content AND PII ({types})"
    if verdict == SENSITIVE:
        return sensitive_reason.strip() or "sensitive content"
    if verdict == PII:
        return f"PII detected ({types})"
    return "nothing sensitive"
