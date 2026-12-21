# Jarvis Guardian

**An intent-aware security layer for AI coding assistants.**

Sits silently between you and your AI assistant — intercepts every prompt, every file read, every tool call — before anything reaches the model.

Protects **Cursor**, **Claude Code**, **Codex CLI**, and the **claude.ai browser interface**.

---

## Install

### macOS / Linux

```bash
curl -sSL https://github.com/drona-jarvis-org/jarvis-guardian-releases/releases/latest/download/install.sh | bash
```

### Windows (PowerShell — run as Administrator)

```powershell
Invoke-WebRequest -Uri "https://github.com/drona-jarvis-org/jarvis-guardian-releases/releases/latest/download/install.ps1" -OutFile install.ps1
.\install.ps1
```

### Non-interactive (CI / team rollout)

```bash
JARVIS_LLM_BACKEND=litellm \
JARVIS_LITELLM_BASE_URL=https://my-litellm.example.com \
JARVIS_LITELLM_MODEL=gpt-4o \
JARVIS_LITELLM_API_KEY=sk-my-key \
bash <(curl -sSL https://github.com/drona-jarvis-org/jarvis-guardian-releases/releases/latest/download/install.sh)
```

After install, open a new terminal:

```bash
jarvis-guardian --version
```

---

## What It Does

```
You type a prompt / AI calls a tool
              ↓
  ┌─────────────────────────────────────────────┐
  │           Jarvis Guardian Hook              │
  │                                             │
  │  ① Credential scan — detect live secrets   │
  │     in prompt text or attached files        │
  │                                             │
  │  ② Sensitive file guard — intercept reads  │
  │     of .env, *.pem, id_rsa, secrets.json…  │
  │                                             │
  │  ③ LLM gate — ask local/remote policy      │
  │     model: "is this action safe?"           │
  │                                             │
  │  ④ Prompt optimizer — vague prompt?        │
  │     suggest model, context, breakdown       │
  └─────────────────────────────────────────────┘
              ↓                    ↓
           BLOCK               ALLOW
  {"continue": false}    prompt reaches AI
```

| AI Tool | How it's hooked | Config file |
|---------|----------------|-------------|
| **Claude Code** | IDE hook | `~/.claude/settings.json` → `UserPromptSubmit`, `PreToolUse` |
| **Cursor** | IDE hook | `~/.cursor/hooks.json` → `beforeSubmitPrompt`, `preToolUse`, `beforeShellExecution` |
| **Codex CLI** | IDE hook | `~/.codex/config.toml` → `before_submit_prompt` |
| **claude.ai browser** | HTTPS proxy | `127.0.0.1:8080` — intercepts completions + file uploads |

---

## Feature 1 — Credential Detection in Prompts

Scans every prompt for live credentials (passwords, API keys, tokens, private keys) before it reaches the model.

**In claude.ai — blocked prompt with safe version:**

> 🔒 **Jarvis Guardian — Sensitive Content Blocked**
>
> Detected: password/key assignment
>
> **Safe version:**
> ```
> give me a curl command to login to api: https://test.com
> user name : vtor
> password : [MASKED]
> ```
> Your message was stopped before reaching Claude.
>
> **Options:**
> - Edit your message to remove the sensitive values and resend
> - Paste the safe version above (credentials are masked)
> - Prefix with `[GO]` to bypass for this message

**In Cursor:**

> ⚠️ Submission blocked by hook — Jarvis denied this action.

---

## Feature 2 — Sensitive File Read Protection

When an AI tool tries to **read** a credential file, Jarvis Guardian intercepts it. Three modes control what happens:

| Mode | What the AI sees |
|------|-----------------|
| `block` *(default)* | Read blocked — AI gets: *"Jarvis Guardian stopped me reading the file"* |
| `mask-send` | File read, all secret values replaced with `[MASKED]`, masked content sent to AI |
| `let-go` | No restriction — file read as-is |

**mask-send in action** — the AI receives:

```
# ⚠ JARVIS GUARDIAN: Sensitive content detected and masked.
# Credential values have been replaced with [MASKED].
# Original credentials were NOT sent to Claude.

password=[MASKED]
```

The AI can still help (fix a config, build a curl command) without seeing the real value.

**Set the mode:**

```bash
# Global
jarvis-guardian --set-file-mode block      # default
jarvis-guardian --set-file-mode mask-send
jarvis-guardian --set-file-mode let-go

# This project only (overrides global)
cd /your/project
jarvis-guardian --set-file-mode mask-send --project
```

**Files protected by default:**

```
.env  .env.*  *.pem  id_rsa  id_dsa  id_ecdsa  id_ed25519  *.ppk
.aws/credentials  .aws/config  credentials.json  secrets.json
*.p12  *.pfx  *.jks  keystore.*  *.key  service_account*.json  auth.json
```

---

## Feature 3 — Discover Sensitive Files with jarvis-graphify

[**jarvis-graphify**](https://github.com/drona-jarvis-org/jarvis-graphify-releases) builds a full knowledge graph of your codebase — every file, function, import, and dependency — and tags files that handle credentials or PII as `"is_sensitive": true`.

Feed that graph to Jarvis Guardian to automatically register all sensitive paths in one command:

```bash
# Step 1: generate the knowledge graph
jarvis-graphify          # produces jarvis-graphify-out/graph.json

# Step 2: register all sensitive files
jarvis-guardian --detect_sensitive_files --graphified_files jarvis-graphify-out/graph.json
```

Jarvis Guardian reads from the graph:
1. `data["sensitive_files"]` — node IDs explicitly tagged by jarvis-graphify
2. `node["is_sensitive"]: true` — per-node flags
3. Credential-name regex — belt-and-suspenders for any remainder

All paths are saved to `sensitive_files.detected_paths`. Every subsequent read of those files is intercepted.

**Without a graph — scan the filesystem directly:**

```bash
jarvis-guardian --detect_sensitive_files
jarvis-guardian --detect_sensitive_files --scan_dir /path/to/project
```

---

## Feature 4 — LLM Gate (Intent Policy)

Every tool call and prompt passes through a configurable policy engine backed by a local or remote LLM:

> *"Is this action safe, intended, and within the obligations for this project?"*

If no → action blocked with a clear explanation.

**Tune the policy** — edit `~/.jarvis_guardian/jarvis_guardian_obligations.txt`. Default blocks:
- Live credentials in prompts
- Sensitive file reads
- Destructive system commands (`rm -rf`, `DROP TABLE`, etc.)
- Prompt injection
- Privilege escalation

---

## LLM Backends

Edit `~/.jarvis_guardian/cursor_gate_config.json` to switch at any time.

### litellm — any OpenAI-compatible API

```json
{
  "backend": "litellm",
  "litellm": {
    "base_url": "https://my-litellm.example.com",
    "model": "gpt-4o",
    "api_key": "sk-my-key"
  }
}
```

Supports: OpenRouter, vLLM, Azure OpenAI, Together AI, Fireworks, LiteLLM proxy, any `/v1/chat/completions` endpoint.

| Env var | Description |
|---|---|
| `JARVIS_LLM_BACKEND=litellm` | Select backend |
| `JARVIS_LITELLM_BASE_URL` | Base URL |
| `JARVIS_LITELLM_MODEL` | Model (default: `gpt-4o`) |
| `JARVIS_LITELLM_API_KEY` | API key |

### ollama — local models, no data leaves your machine

```json
{
  "backend": "ollama",
  "ollama": { "base_url": "http://127.0.0.1:11434", "model": "qwen3:4b" }
}
```

Recommended: `qwen3:4b` (fast, <3 GB RAM), `llama3.2:3b`, `mistral:7b`.

| Env var | Description |
|---|---|
| `JARVIS_LLM_BACKEND=ollama` | Select backend |
| `JARVIS_OLLAMA_BASE_URL` | Server URL (default: `http://127.0.0.1:11434`) |
| `JARVIS_OLLAMA_MODEL` | Model (default: `qwen3:4b`) |

### bedrock — AWS managed models

```json
{
  "backend": "bedrock",
  "bedrock": {
    "region": "us-east-1",
    "model": "anthropic.claude-3-5-sonnet-20241022-v2:0"
  }
}
```

Leave `aws_access_key_id` empty to use IAM roles or instance profiles.

| Env var | Description |
|---|---|
| `JARVIS_LLM_BACKEND=bedrock` | Select backend |
| `JARVIS_BEDROCK_REGION` | AWS region |
| `JARVIS_BEDROCK_MODEL` | Bedrock model ID |
| `JARVIS_AWS_ACCESS_KEY_ID` | AWS access key (or use IAM role) |
| `JARVIS_AWS_SECRET_ACCESS_KEY` | AWS secret key |
| `JARVIS_AWS_SESSION_TOKEN` | Session token (temporary creds) |

---

## All Commands

| Command | Description |
|---|---|
| `jarvis-guardian --version` | Print version and exit |
| **Hooks** | |
| `jarvis-guardian --guard <target>` | Install project-level hooks in CWD |
| `jarvis-guardian --disable <target>` | Remove hooks (backs up to `*.jg-backup`) |
| `jarvis-guardian --enable <target>` | Restore hooks from backup or re-add |
| **Sensitive files** | |
| `jarvis-guardian --set-file-mode block` | Block AI reads of sensitive files *(default)* |
| `jarvis-guardian --set-file-mode mask-send` | Mask secrets, still send file to AI |
| `jarvis-guardian --set-file-mode let-go` | No restriction |
| `jarvis-guardian --set-file-mode <mode> --project` | Set mode for current project only |
| `jarvis-guardian --detect_sensitive_files` | Scan CWD, save paths to config |
| `jarvis-guardian --detect_sensitive_files --scan_dir <dir>` | Scan specific directory |
| `jarvis-guardian --detect_sensitive_files --graphified_files <graph.json>` | Import from jarvis-graphify graph |
| **Hook targets for `--guard` / `--disable` / `--enable`** | |
| `claude` / `cursor` / `codex` / `all` | Per-tool or all tools |
| `global-claude` / `project-cursor` / etc. | Scope: global (`~/`) or project (CWD) |

---

## Project-level Hooks

```bash
cd /your/project

jarvis-guardian --guard all           # Claude Code + Cursor + Codex
jarvis-guardian --guard claude        # Claude Code only
jarvis-guardian --guard cursor        # Cursor only
jarvis-guardian --guard codex         # Codex only
jarvis-guardian --guard claude,cursor
```

Creates `.claude/settings.json`, `.cursor/hooks.json`, `.codex/config.toml` in CWD. Project hooks look for `cursor_gate_config.json` in the project directory first, then fall back to `~/.jarvis_guardian/`.

---

## Disable / Enable

```bash
jarvis-guardian --disable all           # disable globally + in CWD
jarvis-guardian --enable all            # restore everything
jarvis-guardian --disable global-claude # only global Claude Code hook
jarvis-guardian --enable project-cursor # only project Cursor hook
```

Backups written to `<file>.jg-backup` on first disable.

---

## claude.ai Proxy

```bash
bash scripts/start_proxy.sh                # start
bash scripts/install_proxy_autostart.sh    # auto-start on login
bash scripts/stop_proxy.sh                 # stop
```

---

## Troubleshooting

```bash
jarvis-guardian --version                     # binary on PATH?
cat ~/.jarvis_guardian/install.log            # install log
cat ~/.jarvis_guardian/hook_debug.log         # hook execution log
tail -f hooks_audit/cursor_hooks.jsonl        # live audit log
```

If the LLM backend is unreachable, Jarvis Guardian falls back to heuristic-only mode — credential regex still works, policy gating skipped.

---

## Uninstall

```bash
# macOS / Linux — keeps ~/.jarvis_guardian/ config
bash <(curl -sSL https://github.com/drona-jarvis-org/jarvis-guardian-releases/releases/latest/download/uninstall.sh)

# Full removal including config and logs
bash <(curl -sSL https://github.com/drona-jarvis-org/jarvis-guardian-releases/releases/latest/download/uninstall.sh) --purge
```

```powershell
# Windows
.\uninstall.ps1
.\uninstall.ps1 -Purge
```
