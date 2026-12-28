# Jarvis Guardian — Agent

**The client that puts data loss prevention in front of Claude Code, Cursor and
Codex CLI.**

Jarvis Guardian intercepts prompts, tool calls, file attachments and shell
commands *before* they reach an AI model, asks a
[Jarvis Guardian Server](https://github.com/drona-jarvis-org/jarvis-guardian-server)
what is in them, and gives you the choice: send it, mask the secrets,
pseudonymise the personal data, or stop.

Hooks are installed **globally**, not per project — every repository on the
machine is covered the moment you install, including the ones you clone
tomorrow.

> **This is the client half.** Detection runs on the server, which is open
> source too and runs offline by default:
> **[jarvis-guardian-server](https://github.com/drona-jarvis-org/jarvis-guardian-server)**.
> You need one running before the agent does anything useful.

---

## Supported IDEs

| IDE | How it hooks in | Covers |
|---|---|---|
| **Claude Code** | `~/.claude/settings.json` hooks, plus a masking gateway on `ANTHROPIC_BASE_URL` | prompts, tool calls, shell commands, file reads, MCP results — and secrets masked on the wire |
| **Cursor** | `~/.cursor/hooks.json` | prompts, tool calls, shell commands |
| **Codex CLI** | `~/.codex/config.toml` | prompts, tool calls, shell commands |

Install hooks for one or all: `jarvis-guardian --guard claude|cursor|codex|all`.

Nothing is per project. An IDE update that strips a hook is re-asserted by the
tray widget on its next refresh.

## Supported operating systems

| | macOS | Linux | Windows |
|---|:--:|:--:|:--:|
| Hooks for all three IDEs | ● | ● | ● |
| Detection and blocking | ● | ● | ● |
| Masking gateway + self-heal watcher | ● | ● | ● |
| Tray / menu-bar widget | ● | ● | ● |
| Autostart at login | launchd | `.desktop` | installer |
| **Native review dialog** | ● | — | — |
| **Choose a remediation when flagged** | all three IDEs | Claude Code only | Claude Code only |
| Desktop notification banners | ● | — | — |
| Installer package | `.pkg` | `install.sh` | `.ps1` |

**macOS is the best-supported platform, and the gap is worth stating plainly.**

The review dialog is drawn with `osascript`. Off macOS there is no dialog, and
the agent **fails closed** — it never treats "could not ask" as consent.
What that means per IDE:

- **Claude Code** falls back to a numbered menu in the chat itself: the content
  is blocked with the options listed, and your next message (`2`) carries the
  answer. Fully usable, just a keystroke instead of a click.
- **Cursor and Codex CLI** have no such fallback yet. Flagged content is
  blocked, and there is no way to choose masking or anonymising from the
  editor — you would have to remove the sensitive part yourself.

So on Linux and Windows, treat Cursor and Codex as *block-only*. Giving them
the same numbered-menu fallback Claude Code already has is the single highest
value contribution to this repository, and the pattern to copy is right there
in `cli/claude_hook.py` (search for `unavailable`).

Desktop notification banners are macOS-only for the same reason. The events
are still written to the audit log and shown in the tray; you just do not get
a banner. Adding `notify-send` and Windows toasts is a contained change in
`cli/_audit.py`.

**Python 3.10+**, or use the self-contained binary, which bundles its own.
(3.9 reached end of life in October 2025; CI tests 3.10 and 3.12 on all three
operating systems.)

---

## Install

> **Your server must be serving a client build before any of this works.**
> The one-liner below downloads the binary from *your* server, and a freshly
> deployed server has none: `/download/bin/macos` answers 404 and the script
> stops at `could not download the client`. The `/download` page says so
> honestly — it shows **"not published yet"** and greys the button out. Build
> the client and upload it first (see [Building from source](#building-from-source)),
> or install from source — the next section. This repository's releases carry no prebuilt
> binaries, so there is nothing to curl from GitHub either.

Once your server has a build, get the install command from its download page:
`<your-server-url>/download`. It gives you two options, both pointed at that
server automatically (no URL to type):

**Recommended — one-liner (no security prompt):**

```bash
curl -fsSL <your-server-url>/download/setup/macos | bash
```

```bash
curl -fsSL <your-server-url>/download/setup/linux | bash
```

```powershell
irm <your-server-url>/download/setup/windows | iex
```

**macOS installer package:** `<your-server-url>/download/installer/macos` gives you a double-click `JarvisGuardian.pkg`. Unless it's signed with an Apple Developer ID, macOS Gatekeeper will block it on first open — right-click ▸ Open, or run `sudo installer -pkg JarvisGuardian.pkg -target /`. The curl one-liner above doesn't hit this at all, so it's the friction-free default.

### No build on your server yet?

Install from source instead — it needs nothing published and is the path
these docs are tested against. See
**[Building from source](#building-from-source)**: clone, `pip install -e .`,
`--set-server`, `--status`. Then `--login`, `--guard` to wire the IDE hooks
and `--install-tray` for the menu-bar widget; those are exactly the steps the
setup script would have run for you.

`--status` reports `Not configured` until you sign in. That is correct, not
an error.

To make the one-liner work for everyone else, build the self-contained client
(same section, `scripts/build.sh` and friends) and upload it to your server
with `POST /api/v1/install/upload`. After that `/download/bin/<os>` serves it
and `/download/manifest` stops reporting `{"installers":{}}`.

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

## Scanning a project

Everything above guards data **on its way out**. This answers the other
question: what is already sitting in this repository?

```bash
jarvis-guardian --security-scan             # the current directory
jarvis-guardian --security-scan ~/code/api  # somewhere else
jarvis-guardian --security-scan --quiet     # just the report link
```

```
Jarvis Guardian — security scan
  project : payments-api
  folder  : /Users/priya/code/payments-api
  repo    : acme/payments-api (main)
  device  : dev_7f3a9c21b4e05d8f6a1c
  user    : priya  priya@acme.com

  walking… 1,284 file(s) to scan
  scanning… 100%  1284/1284 files  7 finding(s)

⚠ 7 finding(s) across 4 file(s) in 11.3s
  2 critical · 3 high · 2 medium
  2 credential(s) — rotate these, do not just delete the line

Report: https://guardian.example.com/security-scan/scan_9f21c4e7a8b3
```

It **exits non-zero when a credential is found**, so CI can gate on it. PII
alone exits zero — a person's name in a test fixture is not a build failure.

**It reads documents too.** Office files, PDFs, images and mail are
containers, not text — a `.docx` is a zip and a scanned invoice is a picture
of words. None survive a UTF-8 decode, so a folder of contracts used to scan
*clean*. Apache Tika now reads them, with OCR for the ones that are
pictures.

**What is sent** depends on what the file is, and the difference matters:

| | what leaves the machine |
|---|---|
| Source and config files | the **text**, decoded here |
| Office, PDF, image, mail | the **document itself** |

Detection lives on the server — the regex bank, the validators and the NER
ensemble are not things you ship to every laptop — and so does extraction,
because Tika is Java and cannot be embedded in a pip-installed agent. If
uploading documents is wrong for your environment, the server operator can
switch extraction off; they are then reported as skipped, never as scanned.

**What is kept** is the file path, the line, the entity type, the severity
and a masked preview — never the file contents, and never the detected
value. The report is built to be shared, so it must not be a second copy of
the secrets it reports.

Dependencies, build output, binaries and lockfiles are skipped before they
are opened, which is most of the speed. Batches upload four at a time;
documents travel in their own, smaller batches and are capped at 25 MB each.

The report arranges everything as a **folder tree** — sensitive files out of
total at every level, down to each file and what is in it.

The report is filed under your username, your email, and a **device id** —
a random identifier written once to the agent's config, not a MAC address
or disk serial. That device id is what lets the printed link open the
report on a machine that has never signed in to the dashboard.

Findings are graded by the sensitivity labels your organisation has defined
on the server, so a report is written in the words people there already use.

## Command Reference

| Command | What it does |
|---|---|
| `jarvis-guardian --login [--server-url URL]` | Browser sign-in; fetches and stores your key |
| `jarvis-guardian --set-server URL` | Point at a different Jarvis Server (clears the old server's key automatically) |
| `jarvis-guardian --status` | Show config, server reachability, and the timeout ladder |
| `jarvis-guardian --security-scan [FOLDER]` | Scan a project for secrets and sensitive data — source files, Office documents, PDFs and images. Publishes a report on the server and prints its link. Exits non-zero if a credential was found |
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

## Running without the agent

If you cannot install anything on a machine, the server can sit in the path
on its own. Point the client's base URL at it:

```bash
export ANTHROPIC_BASE_URL=<your-server-url>/api/v1/gateway/claude/$API_KEY
export OPENAI_BASE_URL=<your-server-url>/api/v1/gateway/openai/$API_KEY
```

Requests are masked and anonymised on the way out and de-anonymised on the
way back, and every decision is recorded — with nothing installed.

What you give up is everything that is not traffic: a file this agent reads
and never sends, a shell command it runs locally, the URL guard on downloads,
and the dialog that asks you what to do at the moment it matters. The gateway
sees traffic; the agent sees behaviour. Running both is the usual answer.

The `openai` path speaks the chat-completions dialect, so it also covers
Azure OpenAI, LiteLLM, vLLM, TGI, Ollama, Together and Groq. See
[docs/GATEWAY.md](https://github.com/drona-jarvis-org/jarvis-guardian-server/blob/main/docs/GATEWAY.md)
in the server repository.

---

## Switching Servers

`--set-server` (and `--login --server-url ...`) now detect a genuine server change and clear the previous server's key/gateway state automatically — a stale key from the old server can't silently "look" signed in against the new one. You'll need to sign in again after switching, which is expected: different server, different account.

## Building from source

```bash
git clone https://github.com/drona-jarvis-org/jarvis-guardian-agent.git
cd jarvis-guardian-agent
python -m venv .venv && source .venv/bin/activate
pip install -e .
jarvis-guardian --set-server http://localhost:8610
jarvis-guardian --status
```

`pip install -e .` puts `jarvis-guardian` on your PATH pointing at the working
tree, so an edit takes effect on the next invocation — which matters, because
the hooks run the binary fresh each time.

Self-contained binaries:

| Target | Script |
|---|---|
| macOS (current arch) | `scripts/build.sh` |
| macOS universal (Intel + Apple Silicon) | `scripts/build-universal.sh` |
| macOS `.pkg` installer | `scripts/build_macos_pkg.sh` |
| Windows | `scripts/build_windows.ps1` — see [`scripts/WINDOWS_BUILD.md`](scripts/WINDOWS_BUILD.md) |

## Contributing

See [CONTRIBUTING.md](CONTRIBUTING.md). The most useful contributions:

- **The numbered-menu fallback for Cursor and Codex**, so Linux and Windows
  users get a choice instead of a block. `cli/claude_hook.py` already does it;
  the other two hooks do not handle `unavailable` at all.
- **Another IDE or editor.** The hook layer is three small files
  (`cli/claude_hook.py`, `cli/cursor_hook.py`, `cli/codex_hook.py`) over one
  shared decision path — a fourth is mostly a matter of that editor's hook
  format.
- **Linux and Windows notifications**, as above.
- **A case where the agent got in your way.** A prompt that should not have
  been flagged, or a dialog at the wrong moment, is a real bug: a security tool
  people route around protects nobody.

## Security

Found a way past the agent — a path that reaches the model without being
inspected? Please report it privately: see [SECURITY.md](SECURITY.md).

## License

MIT — see [LICENSE](LICENSE).
