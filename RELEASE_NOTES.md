# Release Notes

## 2.1.10

### Corrected the stale-window advice

2.1.6 told you not to re-run `--enable-gateway` because it "rewrites the file,
so the file again post-dates the process". That reasoning was wrong: the
command is idempotent and the file's **timestamp is irrelevant** — only the
*value* matters, and re-running it when the value is already correct changes
nothing either way.

The real rule is simply that **the restart must be the last step**. The
`stale_window` guidance now says that, instead of warning you off a command
that was never the problem.

## 2.1.9

### Removed an X-Jarvis-Timeout header that 2.1.8 should not have shipped

2.1.8 sent an `X-Jarvis-Timeout` header on every server call — the client half
of an unfinished change to propagate `--configure-timeout` down the whole call
chain. It was swept into that release by a broad `git add`, and nothing ever
read it: no server honoured the header, so it did nothing but imply a feature
that did not exist. Removed.

The gap it was meant to close is real and still open: `--configure-timeout`
governs only the client's own hop. A scan is still bounded by
`JARVIS_GUARD_SERVER_TIMEOUT` on the Jarvis Server and by
`llm_provider.timeout_s` on the guard server, and the smallest of the three
wins. Raise those together if a scan needs longer.

## 2.1.8

### A name could survive anonymisation in part of a tool result

Tool results are remediated leaf by leaf, but the SCAN that raises the finding
runs on all leaves joined. Each leaf's `/guardian/apply` then re-ran detection
on that leaf **alone** — and a value that is obvious in full context can be
invisible in an isolated fragment.

Measured on a Confluence page: the body leaf mapped
`{Ravindra Kulkarni, DOB, Aadhaar, PAN, account}`, while the short title leaf
`"POC Doc — Ravindra Kulkarni onboarding"` detected **nothing** and kept the
name verbatim. The page came back anonymised everywhere except the one place
the name was most readable.

Now the combined text — the same text that was scanned — is remediated once,
and the returned mapping is applied to every leaf (longest original first, so a
short value that is a substring of a longer one cannot corrupt it). Coverage
matches the scan, and it is **one** server call instead of one per leaf (1.4s +
21s for two leaves in that test).

Mask-only actions return no mapping, so those still remediate per leaf.

## 2.1.7

### One way to ask, for every medium

The 2.1.5 fix below landed on the Claude Code **prompt** path only. Tool
results, Cursor prompts and Codex shell commands still hardcoded
`mask_all`/`mask_and_anonymise`, so the identical Confluence paragraph came back
**masked** after choosing anonymise — the exact bug that had just been fixed one
surface over. Reported against a `getConfluencePage` response, where Aadhaar and
PAN rendered as `[MASKED]` instead of pseudonyms.

Each hook deciding for itself is *why* they drifted. `_inspect.ask_remediation`
is now the single place that decides how to ask and what to offer, driven by the
server's `actions` for the verdict rather than a per-hook literal:

| verdict | how you are asked | options |
|---|---|---|
| `sensitive` | 3-button dialog | mask |
| `pii` | 3-button dialog | anonymise |
| `both` | list chooser | anonymise · mask · mask_and_anonymise · mask_all |

Covers **prompt, attached files/context, shell commands, tool results and
connector responses** — every medium asked identically. Adding an action
server-side now reaches every surface with no client change.

## 2.1.6

### The gateway tells you which problem it has

Three different situations produced the same vague "gateway is not active", each
needing a different fix — and one left you looping:

| state | meaning | fix |
|---|---|---|
| `stale_window` | `settings.json` is already correct; this IDE window launched before that value was written | restart the IDE — and make the restart the **last** step |
| `key_rotated` | points at the gateway but with an **old** api_key (a re-login issues a new one), so requests 401 | `--enable-gateway`, then restart |
| `disabled` | never enabled | `--enable-gateway`, then restart |
| `unconfigured` | no server/key | `--login` |

`--status` now prints the state and the exact next step, so it is checkable
without triggering a scan.

Observed: Claude launched 23:51:01, `settings.json` written 23:54:31 — still
"not active" after a restart, because the restart came *before* the write.

> **Corrected in 2.1.10:** 2.1.6 shipped guidance claiming that re-running
> `--enable-gateway` "re-arms the trap". That was wrong — the command is
> idempotent and the file's timestamp is irrelevant; only the *value* matters.
> The rule is simply that the restart must come last.

## 2.1.5

### mask means mask, anonymise means anonymise

A `both` verdict offered only `mask_all` and `mask_and_anonymise`, so the client
had to wire "anonymise" onto `mask_and_anonymise` — which masks credentials
**first** and anonymises whatever survives. Choosing anonymise on an onboarding
paragraph therefore **masked** the Aadhaar, PAN, bank account, IFSC and UPI, and
pseudonymised only the name, DOB and address.

Three reported symptoms, one cause:

- tag-shaped output (`<bank_account>…`) where pseudonyms were expected
- `pii_requests` rows with empty `type_counts` — the anonymise pass ran on text
  already masked, so there was nothing left to find. One audit row recorded the
  **original** value as `[MASKED]`
- no de-anonymisation of the reply: masking is irreversible, so only the three
  pseudonymised values were ever in the restore pool

`both` now offers `mask`, `anonymise`, `mask_and_anonymise` and `mask_all`.
Nothing ships a live secret either way — anonymise substitutes a realistic
pseudonym, so the real value still never leaves; the difference is that a
pseudonym is **reversible** and a mask is not. That trade-off is yours to make.

Requires more than three buttons, so `both` uses a list chooser.

## 2.1.4

### You are now told when an anonymised reply will not be restored

Choosing **anonymise** replaced your data with pseudonyms on the way out, and
then the reply came back still full of pseudonyms with no explanation. That
looked like de-anonymisation was broken. It is not — the server side is exact
(`/pii/deanonymize` restored 3/3 values in testing) — but **restoration happens
only on the masking gateway's response path**. No IDE hook sees a model reply's
text in time to rewrite it.

So with the gateway off, the pseudonyms the model was given are the pseudonyms
you read back, permanently. That is a legitimate way to run — the real values
simply never leave your machine — but it was completely silent.

Now, when you pick an action that anonymises and restoration cannot happen, the
turn itself says so, and a one-time banner points at the fix:

```
jarvis-guardian --enable-gateway     # then restart your IDE
```

The two cases are distinguished: gateway never enabled, versus enabled *after*
this IDE window launched (`ANTHROPIC_BASE_URL` is read once at process start).
Previously only the second case warned, and only via a banner.

## 2.1.3

### The IDE was killing the hook mid-decision, and sending the prompt anyway

This is the "it detects it but doesn't stop it" bug. The server was never at
fault — it returned `verdict=both` correctly every time. The client was never
reached with the answer:

```
21:32:37  REQUEST /guardian/inspect  content_len=640
21:33:20  /inspect verdict=both sensitive=True pii=True   <- 43 seconds
```

**Claude Code kills a hook after 60 seconds and continues without it.** A 43s
scan plus a review dialog does not fit in 60s, so the hook was killed and the
prompt went to the model unremediated — the gate failing OPEN at the exact
moment it had found something. Guardian never wrote a `timeout` into its hook
entries, so Claude Code's 60s default applied.

`--guard` now writes an explicit timeout into `~/.claude/settings.json`.

### Configurable timeouts

Three nested waits, and the outer one must always outlast the inner ones:

| wait | default | on expiry |
|---|---|---|
| request (each server call) | 600s (10 min) | fails **open** for scan/check-file/url-check |
| dialog (your decision) | 300s (5 min) | fails **closed** — counted as Stop |
| IDE hook | derived: `request x2 + dialog + 60` = 1560s | IDE continues **without** the hook |

The IDE hook value is derived rather than set by hand, so raising a timeout can
never leave the IDE's patience shorter than the work it is waiting on — which
is precisely the inversion that caused the bug above.

```bash
jarvis-guardian --configure-timeout                 # show the current ladder
jarvis-guardian --configure-timeout 900             # 15 min per server call
jarvis-guardian --configure-timeout 900 --dialog-timeout 420
jarvis-guardian --guard                             # write the new hook timeout
```

Re-run `--guard` after changing a timeout and restart the IDE — hook config is
read once at launch. `--status` now prints the ladder.

Cursor and Codex do not document a per-hook timeout, so nothing is written for
them; if a scan outlives their internal limit they behave the way Claude Code
did before this change.

## 2.1.2

### Client timeouts raised to 3 minutes

Detection is an LLM round trip on the server, and jarvis_guard_server runs the
model on CPU — a cold scan there was measured at 195s. The client's generic
timeout was **20 seconds**. Every call using it (`scan`, `check-file`,
`url-check`, `mask`) gave up long before a legitimate verdict could arrive, and
because those calls fail OPEN, the content was then waved through as if it had
been found clean. Now 180s, matching what `/inspect` and `/apply` already used.

The native dialog's decision window went from 30s to 180s as well — 30 seconds
to read what was found and choose was tight enough that timing out (which
fails closed, blocking the message) was a routine outcome rather than an
exceptional one.

### A numbered menu when the dialog cannot be shown

`show_block_dialog` returned `"stop"` both when the user pressed Stop and when
there was no way to ask at all — non-macOS, a headless session, a refused
Accessibility prompt. Those are different situations, and collapsing them left
anyone without a GUI permanently blocked with no route to a decision.

It now returns `"unavailable"` for the second case, and the Claude Code hook
falls back to asking in text:

```
🔒 Jarvis Guardian blocked this — sensitive content AND PII (aadhaar_number, pan).

Reply with the NUMBER of your choice:
  1. send as-is — nothing is removed
  2. mask & send — mask BOTH the secret(s) AND the personal data
  3. anonymise & send — mask the secret(s), pseudonymise the personal data
  4. cancel — send nothing, drop this message
  5. edit — send nothing, so you can edit and resend
```

Options are **numbered** because this answer has to be typed: "2" is faster and
harder to get wrong than "mask & send", and a digit is unambiguous where a word
was not — `mask` meant the plain single-category action on one verdict and the
combined action on another, which previously needed verdict-scoped word
parsing to resolve. The words still work for anyone who prefers them, and
matching stays scoped to the actions the current verdict actually offered.

Still fail-closed: nothing is sent until a choice actually arrives.

### Tool-call plumbing exclusion widened

Only what a tool *returns* is scanned; the connector's own plumbing never was
and still is not. The exclusion list now also covers `_links`, `self`, `next`,
`webui`, `tinyui`, `avatar*`, `icon*`, `download_url`, `refresh_token`,
`id_token`, `bearer`, `client_id`, `client_secret`, `secret`, `password`,
`cookie`/`set_cookie` and `header` — the fields Confluence/Jira-style envelopes
actually carry. Rewriting one of those corrupts the tool call rather than
protecting anything.

On the request side nothing changes, because nothing was ever sent: `PreToolUse`
only ever forwards a `file_path`/`path`/`command`, so an MCP call's cloudId,
headers and auth are not transmitted at all.

## 2.1.1

### Claude Code now asks with a native dialog, not a typed reply

UserPromptSubmit used to block the prompt and wait for your *next* message to
carry the answer ("mask", "anonymise", …) — the only option, since a
UserPromptSubmit hook can't render buttons and a block erases the prompt from
context. It turns out the hook process blocks synchronously anyway while it
runs, so it can show the same native macOS alert dialog Cursor and Codex
already use and get an answer within that same invocation — no reply-parsing,
no separate "what did you mean by mask" step. Claude Code now shows exactly
the same Stop / \<remediation\> / Proceed Anyway (or Stop / Mask & Send /
Anonymise for `both`) dialog the other two IDEs do.

### Fixed a crash in tool-result remediation

Picking a remediation (Mask & Send / Anonymise) for a tool result — a
Confluence page, a Jira ticket, any MCP fetch — crashed the hook outright
(`KeyError: 'ok'`) right after the dialog closed, because `apply_action()`
never returned the key the remediation step checked. The result: the
scan-then-ask flow introduced for tool results correctly asked what to do,
but silently failed to ever deliver a remediated result — every tool result
with a finding effectively got dropped. Fixed by having `apply_action()`
return the `ok` field it was always missing.

### De-anonymisation now explains itself instead of silently doing nothing

Restoring an anonymised value in a model's reply only ever happens on the
masking gateway's response path — no other hook event sees a reply's text to
restore it. Enabling the gateway (or refreshing a key) only takes effect for
an IDE window opened *after* that point, because `ANTHROPIC_BASE_URL` is read
once at process launch. A window already open at the time kept sending
requests straight to `api.anthropic.com`, so an anonymised value would never
come back restored, with nothing to explain why. Now that mismatch is
detected right when it would matter (immediately after an anonymise action)
and surfaces a one-time "Jarvis Guardian — Restart Needed" notification
instead of leaving it a silent gap.

## 2.1.0

### Both detection chains now run on every review, and one menu covers the result

Previously the client called the credential gate first and ran the PII scan
**only if that came back clean**. Two things went wrong in practice:

- A `blocked` credential verdict short-circuited the PII pass entirely. A
  Confluence page and an onboarding document — both carrying Aadhaar, PAN, card
  and bank data — were blocked by the chain that has no vocabulary for those
  formats, while the chain that could have anonymised them never ran. The user's
  only option came from the stage that couldn't read the content.
- `mask` meant different things in the two menus (it meant *anonymise* in the PII
  one), which is impossible to reason about when a document trips both.

Now one `POST /api/v1/guardian/inspect` call runs both chains server-side,
concurrently, and returns a single verdict:

| verdict | found | options offered |
|---|---|---|
| `clean` | nothing | sent through |
| `sensitive` | credentials only | `proceed` · `mask` · `cancel` · `edit` |
| `pii` | personal data only | `proceed` · `anonymise` · `cancel` · `edit` |
| `both` | both | `proceed` · `mask & send` · `anonymise` · `cancel` · `edit` |

`both` deliberately never offers a half-measure that touches only one
category — see "Mask & Send vs. Anonymise for mixed findings" below for how
that got split into two full remediations instead of one.

Remediation runs through `POST /api/v1/guardian/apply`, which masks credentials
**before** anonymising, so the anonymisation pool never receives a live secret.

Applies to every path the client reviews, in all three IDEs:

- Claude Code — prompts + attachments, and tool/MCP results
- Cursor — prompts + attachments, and tool/MCP results
- Codex CLI — shell commands, and tool results

A shell command can carry a token *and* an id in a query string, so those go
through both chains too.

### PAN and Aadhaar detection

Server-side, both are now covered at every pipeline stage — regex, NER
(Presidio), the small models (GLiNER), and the LLM prompts. The regex layer
gained a **discovery** stage: it previously only re-ranked entities another
detector had already proposed, so a PAN that the LLM omitted was caught by
nothing and reached the output verbatim. Aadhaar is accepted on a valid Verhoeff
check digit **or** an explicit nearby label, because synthetic and test Aadhaars
fail the checksum and still need redacting.

IFSC codes are deliberately **not** flagged — they identify a public bank branch,
not a person.

### Mask & Send vs. Anonymise for mixed findings

A `both` verdict (secret + PII in the same content) previously offered exactly
one combined action — mask the secret, then anonymise the PII — and nothing
else besides proceed/cancel/edit. There was no way to ask for the PII to be
masked instead of anonymised without also leaving the secret exposed.

Now `both` offers two full remediations, and every one of them masks the
secret unconditionally — neither can ship a live credential:

- **`mask & send`** — secret(s) masked **and** personal data masked
- **`anonymise`** — secret(s) masked **and** personal data anonymised (unchanged from before, just renamed)

In Claude Code's text menu, `mask`/`anonymise` mean the plain single-category
action on a `sensitive`/`pii`-only verdict and the new combined action on a
`both` verdict — the same short word, not new vocabulary, disambiguated by
which actions the current verdict actually offers.

In Cursor and Codex's native dialog, `both` now shows Stop / Mask & Send /
Anonymise — spending the third button on the second remediation instead of
"Proceed Anyway", since `both` never offered an unremediated send anyway.

### Tool results (Confluence/Jira/Slack fetches, shell output, any MCP call) now ask before remediating

Previously a tool result carrying a credential or PII was auto-remediated
silently — the credential half always got masked with no confirmation, and
the PII half was auto-anonymised (gateway routed) or auto-redacted to
placeholders (no gateway), also with no confirmation. Two problems with that
in practice:

- You had no chance to review before your Confluence page, ticket, or command
  output got rewritten — it just happened, with no visibility into what was
  found or why.
- The scan walked the tool result's *entire* JSON shape indiscriminately,
  which meant an MCP envelope's own plumbing — its connection URL, a
  request/trace id, an embedded auth token a connector attaches to its
  response — could get swept up and mangled right alongside the actual
  content, corrupting the tool call rather than protecting anything.

Both are fixed. Tool results now go through the same scan → describe what was
found → ask → remediate flow a prompt gets, in all three IDEs — nothing is
auto-masked, auto-anonymised, or auto-redacted without you seeing what was
found (sensitive content, PII, or both — with the actual reason/types named)
and choosing what to do. And only the tool's actual returned content is ever
scanned: known plumbing field names (`url`, `uri`, `_meta`, `token`, `auth`,
`credentials`, and similar) are excluded from the walk entirely, so a
connector's own metadata is never mistaken for your data.

If there's no way to ask (not macOS, or the dialog times out), the result is
withheld — the same fail-closed policy already used for a failed prompt
remediation elsewhere in this client.

### Other

- Native dialogs (Cursor/Codex) label the middle button to match the verdict.
  macOS caps a dialog at three buttons, so the remediations share one.
- Reply parsing accepts abbreviations and backticks (`m`, `a`, `b`, `` `mask` ``).
- `--version` now reports the real version. It was pinned at `2.0.0` in source
  while the server was already distributing 2.0.3, which made a current install
  look stale.
- Removed dead code paths left behind by the sequential flow
  (`scan_prompt_and_attachments`, `_handle_prompt_pii`, `_handle_cmd_pii`,
  `_handle_pii_menu_reply`).

### Upgrade notes

Requires a Jarvis Server that serves `/api/v1/guardian/inspect` and
`/api/v1/guardian/apply`. Against an older server those calls fail closed —
`reachable: false` — and the client reports that it could not confirm
remediation rather than sending content through unchecked.

---

## 1.1.1

- Tool-result scanning, including MCP tools (Confluence, Jira, Slack)
- Seamless masking gateway for Claude Code
- Background gateway self-heal watcher

## 1.1.0

- Three-mode sensitive-file protection via `--set-file-mode`
  (`block` default, `mask-send`, `let-go`)
- Fixed sensitive-file detection in jarvis-graphify `graph.json`

## 1.0.0

- Initial release: IDE hooks for Cursor, Claude Code, and Codex CLI;
  credential detection and masking; sensitive-file guarding; LLM policy gating
