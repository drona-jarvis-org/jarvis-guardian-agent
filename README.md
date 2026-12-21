# Jarvis Guardian

**IDE security client for Claude Code, Cursor, and Codex CLI — thin client for a Jarvis Server.**

Jarvis Guardian intercepts prompts, tool calls, and shell commands before they reach an AI model, and calls your organization's **Jarvis Server** to decide whether to block, mask, or pass them through. There is no local/offline detection backend and no per-project setup — one server, one global config, every IDE on the machine covered the same way.

---

## Install

Get the install command from your Jarvis Server's download page: `<your-server-url>/download`. It gives you two options, both pointed at that server automatically (no URL to type):

**Recommended — one-liner (no security prompt):**
```bash
curl -fsSL <your-server-url>/download/setup/macos | bash
```
Same one-liner works for Linux. For Windows, the download page gives you a PowerShell script instead.

**macOS installer package:** `<your-server-url>/download/installer/macos` gives you a double-click `JarvisGuardian.pkg`. Unless it's signed with an Apple Developer ID, macOS Gatekeeper will block it on first open — right-click ▸ Open, or run `sudo installer -pkg JarvisGuardian.pkg -target /`. The curl one-liner above doesn't hit this at all, so it's the friction-free default.

### What the installer does
1. Downloads the `jarvis-guardian` binary (self-contained, no Python needed) to `~/.local/bin`.
2. Points it at your Jarvis Server (`--set-server`).
3. Installs the IDE hooks for Claude Code, Cursor, and Codex CLI (`--guard`).
4. Installs the tray / menu-bar widget (`--install-tray`).
5. Opens your browser to sign in and fetch your key (`--login`) — no key to copy/paste.

Signing in automatically also enables the Claude Code masking gateway and installs the self-heal watcher for it — nothing else to run afterward.

If you skip or close the browser sign-in during install, nothing is broken: hooks and the tray are already active, they'll just show "sign-in needed" until you finish it.

## Signing In

Three ways, all equivalent:
```bash
jarvis-guardian --login
```
- Click the Jarvis icon in the menu bar / tray → **Sign in / refresh key**.
- Just wait — the tray notices an expired key and prompts again automatically.

`--login` opens `<server>/activate?code=...` in your default browser, you log in with your Jarvis Server account, and the CLI polls until the key lands — no copy-pasting a token.

## Uninstall

```bash
jarvis-guardian --uninstall
```
Removes the IDE hooks, the tray widget + its autostart, the gateway watcher, `~/.jarvis_guardian` (holds your key), and the binary itself. This is the *only* way to disable Guardian — there's no separate on/off switch, because a client that can be silently switched off isn't a security control.

If you installed via the `.pkg`, the binary went to `/usr/local/bin` as root and needs `sudo` to remove:
```bash
sudo rm -f /usr/local/bin/jarvis-guardian
sudo pkgutil --forget io.jarvisguardian.agent
```

## How It Works

```
IDE (Claude Code / Cursor / Codex) → hook fires → jarvis-guardian --*_hook
                                                          │
                                                          ▼
                                              Jarvis Server (your org's)
                                     /guardian/inspect → BOTH chains at once:
                                       credential gate + PII/PHI/PCI pipeline
                                     /guardian/apply   → mask / anonymise / both
                                    (all of it delegated to jarvis_guard_server)
```

- **Hooks**: installed globally (`~/.claude/settings.json`, `~/.cursor/hooks.json`, `~/.codex/config.toml`), not per-project — every project on the machine is covered the moment you install.
- **Masking gateway**: once enabled (automatic after your first sign-in), `ANTHROPIC_BASE_URL` points at the Jarvis Server's gateway, so secrets are masked on the wire for every Claude Code request — nothing to click, "Mask & Proceed" just happens. If the server is unreachable, requests fail rather than silently bypassing masking.
- **Self-heal watcher**: Claude Code periodically rewrites its own `settings.json` and can silently clear `ANTHROPIC_BASE_URL`. A background job (installed automatically) checks every 5 minutes and restores it, with a one-time desktop notification if it had to.
- **Tray widget**: shows sign-in status (purple = ok, red = needs sign-in), refreshes every 30s, and re-asserts the hooks + gateway setting on each refresh — an IDE update that strips a hook heals itself without you noticing.
- **All detection is server-side.** There's no local model, no `--guard` backend picker, and no per-project config file — that entire flow from earlier versions of this client is gone. Point at a server, sign in, done.

### Both chains, one decision

Everything the client sends for review — a typed prompt, an attached file, a
tool/MCP result, a shell command — goes through **both** detection chains in a
single `/api/v1/guardian/inspect` call:

- the **credential gate** (API keys, tokens, passwords)
- the **PII/PHI/PCI pipeline** (names, emails, national ids, cards, accounts)

They run concurrently server-side, so one round trip costs the slower chain
rather than the sum. Earlier versions called them in sequence and only ran the
PII scan if the credential scan came back clean — so a document that tripped the
credential gate was blocked by the chain that had no vocabulary for its contents,
and the chain that could have anonymised it never ran.

The merged verdict decides what you're offered:

| verdict | what was found | your options |
|---|---|---|
| `clean` | nothing | sent straight through |
| `sensitive` | credentials only | `proceed` · `mask` · `cancel` · `edit` |
| `pii` | personal data only | `proceed` · `anonymise` · `cancel` · `edit` |
| `both` | both | `proceed` · `mask` · `anonymise` · `mask & anonymise` · `mask everything` · `cancel` · `edit` |

`both` offers **every** remediation, including the single-category ones,
because the choice is yours and masking is irreversible:

- **`mask`** — mask the secret(s) only
- **`anonymise`** — anonymise everything, reversible pseudonyms
- **`mask & anonymise`** — mask the secret(s) AND pseudonymise the personal data
- **`mask everything`** — nothing restorable

**mask means mask only; anonymise means anonymise only.** Nothing ships a live
secret either way — anonymise substitutes a realistic pseudonym, so the real
value still never leaves. The difference is that a pseudonym is **reversible**
and a mask is not.

> Earlier versions offered only the two combined actions, so "anonymise" was
> wired to mask-then-anonymise: choosing it **masked** the Aadhaar, PAN, bank
> account, IFSC and UPI and pseudonymised only the name, DOB and address — and
> masked values can never be restored in the reply.

## Every medium is asked the same way

A prompt, an attached file, a shell command, a tool result and a connector
response are different *sources* of the same question: this content was
flagged — what should happen to it? One function decides how to ask and what to
offer (`_inspect.ask_remediation`), driven by the actions the server returns for
the verdict:

| verdict | how you are asked | options |
|---|---|---|
| `sensitive` | 3-button dialog | mask |
| `pii` | 3-button dialog | anonymise |
| `both` | list chooser | anonymise · mask · mask & anonymise · mask everything |

`display dialog` caps at three buttons, so `both` uses a list chooser rather
than squeezing three remediations into two slots — which is exactly what forced
"anonymise" to mean mask-then-anonymise before.

Each hook used to decide for itself, and they drifted: the prompt path was fixed
while tool results still masked. Adding an action server-side now reaches every
surface with no client change.

All three IDEs show the same native macOS alert dialog — Claude Code used to
block and wait for a typed reply ("mask", "anonymise", …), but now asks with
the same dialog Cursor and Codex already used, since the hook can show it and
get an answer synchronously without erasing the prompt first. macOS caps a
dialog at three buttons, so `sensitive`/`pii` (one remediation choice) keep
Stop / \<remediation\> / Proceed Anyway, while `both` (two remediation
choices) spends the third button on the second remediation instead of
Proceed Anyway — Stop / Mask & Send / Anonymise. `both` never offered an
unremediated send anyway, so nothing is lost there, only traded for a real
second choice. You get 3 minutes to decide; letting it time out counts as
Stop, never as consent.

Where that dialog **can't** be drawn — not macOS, a headless session, a
refused Accessibility prompt — Claude Code asks in text instead of
dead-ending, with the options numbered so the answer is quick to type:

```
🔒 Jarvis Guardian blocked this — sensitive content AND PII (aadhaar_number, pan).

Reply with the NUMBER of your choice:
  1. send as-is — nothing is removed
  2. mask & send — mask BOTH the secret(s) AND the personal data
  3. anonymise & send — mask the secret(s), pseudonymise the personal data
  4. cancel — send nothing, drop this message
  5. edit — send nothing, so you can edit and resend
```

Reply `2` (the word `mask & send` also works). Nothing is sent until a choice
arrives.

When the gateway is active and the finding is PII-only, anonymisation happens
seamlessly with no prompt — the gateway substitutes on the wire and restores the
real values in the reply.

If you choose anonymise while the gateway is **off**, Guardian now says so in
the reply itself rather than leaving you to wonder why the pseudonyms stayed:
the real values never left your machine, and nothing can restore them without
the gateway in the path.

De-anonymising a reply only ever happens on the gateway's response path —
there's no other hook event that sees a model reply's text to restore it.
Enabling the gateway (or a fresh sign-in) only takes effect for IDE windows
opened *after* that point, since `ANTHROPIC_BASE_URL` is read once at launch.
If you anonymise something and the reply never restores the real values, a
"Jarvis Guardian — Restart Needed" notification means exactly that: quit and
reopen the IDE so its traffic actually starts flowing through the gateway.

### Tool results (MCP calls, Confluence/Jira/Slack fetches, shell output)

A tool call — reading a Confluence page, running a shell command, an MCP
fetch — can hand the model back a credential or PII just as easily as a typed
prompt can. This goes through the exact same scan → describe what was found →
ask → remediate flow as a prompt, in all three IDEs: nothing is auto-masked,
auto-anonymised, or auto-redacted without you seeing what was found and
choosing what to do about it first.

Only the tool's actual returned **content** is ever scanned or touched.
Fields that are the tool call's own plumbing — an MCP envelope's connection
URL, a request/trace id, an embedded auth token or API key the connector
attaches to its response — are excluded from the scan entirely by field name
(`url`, `uri`, `_meta`, `token`, `auth`, `credentials`, and similar), so
they're never mistaken for your data and never rewritten. Only what the tool
actually fetched gets reviewed.

If there's no way to ask (not macOS, or the dialog times out), the result is
withheld rather than passed through unremediated — the same fail-closed
policy used everywhere else in this client.

## Timeouts

Detection is an LLM round trip on your Jarvis Server, and it is not fast — a
single onboarding paragraph measured 43s, and a cold call against a CPU-hosted
model measured 195s. Three waits are nested around that, and they must stay in
order:

| wait | default | what it covers | on expiry |
|---|---|---|---|
| **request** | 600s (10 min) | each HTTP call to the Jarvis Server | fails **open** for scan/check-file/url-check |
| **dialog** | 300s (5 min) | your time to read the finding and choose | fails **closed** — counted as Stop |
| **IDE hook** | *derived* | what the IDE allows one hook run | IDE continues **without** the hook |

The IDE hook timeout is **derived**, never set by hand:
`request × 2 + dialog + 60` (600×2 + 300 + 60 = **1560s** by default). It has to
outlast a worst-case turn — inspect, then you deciding, then apply.

This matters more than it looks. Claude Code's own default is **60 seconds**,
and it *continues without the hook* when that expires. A 43s scan plus a review
dialog blew that budget, so a correctly-detected `both` verdict was abandoned
mid-dialog and the prompt reached the model unremediated — the gate failing
open at the exact moment it had found something. `--guard` now writes the
derived timeout into `~/.claude/settings.json` so that cannot happen.

```bash
jarvis-guardian --configure-timeout                 # show the current ladder
jarvis-guardian --configure-timeout 900             # 15 min per server call
jarvis-guardian --configure-timeout 900 --dialog-timeout 420
jarvis-guardian --guard                             # write the new hook timeout
```

Re-run `--guard` after changing a timeout, then **restart the IDE** — hook
config is read once at launch. `--status` prints the current ladder.

Cursor and Codex don't document a per-hook timeout, so nothing is written for
them; if a scan outlives their internal limit they behave like Claude Code did
before this change.

## Command Reference

| Command | What it does |
|---|---|
| `jarvis-guardian --login [--server-url URL]` | Browser sign-in; fetches and stores your key |
| `jarvis-guardian --set-server URL` | Point at a different Jarvis Server (clears the old server's key automatically) |
| `jarvis-guardian --status` | Show config, server reachability, and the timeout ladder |
| `jarvis-guardian --configure-timeout [SECONDS]` | Show or set the per-request timeout (default 600). The IDE hook timeout is derived from it — re-run `--guard` afterwards |
| `jarvis-guardian --configure-timeout N --dialog-timeout M` | Also set how long the review dialog waits (default 300; expiry = Stop) |
| `jarvis-guardian --guard [claude\|cursor\|codex\|all]` | (Re)install IDE hooks (default: all) |
| `jarvis-guardian --unguard [claude\|cursor\|codex\|all]` | Remove IDE hooks |
| `jarvis-guardian --enable-gateway` / `--disable-gateway` | Toggle the Claude Code masking gateway manually |
| `jarvis-guardian --install-watcher` / `--uninstall-watcher` | Toggle the gateway self-heal job |
| `jarvis-guardian --tray` | Run the tray widget in the foreground |
| `jarvis-guardian --install-tray` / `--uninstall-tray` | Toggle tray autostart at login |
| `jarvis-guardian --uninstall` | Remove everything |
| `jarvis-guardian --last-block` | Show the most recent block event |
| `jarvis-guardian --logs [--logs-n N] [--logs-ide IDE] [--logs-type TYPE]` | Local audit log |
| `jarvis-guardian --version` | Print version |

`--configure` (server URL + username + password → api_key) still works for non-interactive/headless setups where a browser isn't available, but `--login` is the default path.

## Switching Servers

`--set-server` (and `--login --server-url ...`) now detect a genuine server change and clear the previous server's key/gateway state automatically — a stale key from the old server can't silently "look" signed in against the new one. You'll need to sign in again after switching, which is expected: different server, different account.

## License
See `LICENSE`.
