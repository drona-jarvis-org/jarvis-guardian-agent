"""
Jarvis Guardian — global hook installer.

Installs the IDE hooks that call this client. There is no per-project or
enable/disable state here anymore: once installed, Guardian is active for
every prompt, and enablement is controlled centrally from the Jarvis Server UI.

    jarvis-guardian --guard          # install Claude + Cursor + Codex hooks
    jarvis-guardian --guard claude   # just one
    jarvis-guardian --unguard        # remove them
"""
from __future__ import annotations

import json
from pathlib import Path

_MARKER = "jarvis-guardian"

# Resilient command: locate the binary, then exec it with the hook flag.
# {fallback} is what to print if the binary is missing (so the IDE proceeds).
_CMD_TEMPLATE = (
    "bash -c '"
    "JG=$(command -v jarvis-guardian 2>/dev/null); "
    r"""for _d in "$HOME/.local/bin" "/usr/local/bin" "/opt/homebrew/bin"; """
    r"""do [ -z "$JG" ] && [ -x "$_d/jarvis-guardian" ] && JG="$_d/jarvis-guardian"; done; """
    """test -x "${{JG:-}}" || {{ printf '{fallback}'; exit 0; }}; """
    '''exec "$JG" {flag} {hook}\''''
)


def _cmd(flag: str, hook: str, fallback: str) -> str:
    return _CMD_TEMPLATE.format(flag=flag, hook=hook, fallback=fallback)


def _load(p: Path) -> dict:
    try:
        d = json.loads(p.read_text(encoding="utf-8"))
        return d if isinstance(d, dict) else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _save(p: Path, cfg: dict) -> bool:
    """Write only if the content actually changed. Returns True if it wrote —
    lets callers stay quiet when a periodic self-heal finds nothing to do."""
    p.parent.mkdir(parents=True, exist_ok=True)
    text = json.dumps(cfg, indent=2, ensure_ascii=False) + "\n"
    if p.exists() and p.read_text(encoding="utf-8") == text:
        return False
    p.write_text(text, encoding="utf-8")
    return True


# ── Claude Code (~/.claude/settings.json) ────────────────────────────────────

_CLAUDE_HOOKS = ["UserPromptSubmit", "PreToolUse", "PostToolUse"]

def _claude_hook_timeout() -> int:
    """Seconds Claude Code must allow this hook before killing it.

    Claude Code kills an over-running hook and CONTINUES WITHOUT IT. Its
    default is 60s, which this hook cannot live inside: a scan is an LLM round
    trip on the server (43s observed for one onboarding paragraph, 195s for a
    cold call against a CPU-hosted model) and the review dialog then waits on a
    human. At the default, a correctly-detected `both` verdict was abandoned
    mid-dialog and the prompt reached the model unremediated — the gate failing
    OPEN at the exact moment it had found something.

    Derived from the configured timeouts (request x2 + dialog + 60) rather than
    fixed here, so raising --configure-timeout can never leave the IDE's
    patience shorter than the work it is waiting on. Written into settings.json
    at --guard time, so changing a timeout means re-running --guard.
    """
    from jarvis_guardian.cli._server import hook_timeout
    return hook_timeout()


def _install_claude(remove: bool = False, quiet: bool = False) -> None:
    p = Path.home() / ".claude" / "settings.json"
    cfg = _load(p)
    hooks = cfg.setdefault("hooks", {})
    # Sweep OUR entries from every hook key, not just the ones we currently
    # install — otherwise an entry under a key an older version used (or the
    # legacy standalone installer added) survives upgrades forever.
    for entries in hooks.values():
        if isinstance(entries, list):
            entries[:] = [e for e in entries if not (isinstance(e, dict) and any(
                isinstance(h, dict) and _MARKER in h.get("command", "") for h in e.get("hooks", [])))]
    for hook_name in _CLAUDE_HOOKS:
        if not remove:
            hooks.setdefault(hook_name, []).append(
                {"hooks": [{"type": "command",
                            "command": _cmd("--claude_hook", hook_name, "{}"),
                            "timeout": _claude_hook_timeout()}]})
    changed = _save(p, cfg)
    if changed and not quiet:
        print(f"  Claude Code hooks {'removed' if remove else 'installed'}: {p}")


# ── Cursor (~/.cursor/hooks.json) ────────────────────────────────────────────

_CURSOR_HOOKS = ["beforeSubmitPrompt", "beforeShellExecution", "postToolUse"]


def _install_cursor(remove: bool = False, quiet: bool = False) -> None:
    p = Path.home() / ".cursor" / "hooks.json"
    cfg = _load(p)
    cfg.setdefault("version", 1)
    hooks = cfg.setdefault("hooks", {})
    # Same all-keys sweep as _install_claude — see comment there.
    for entries in hooks.values():
        if isinstance(entries, list):
            entries[:] = [e for e in entries if not (isinstance(e, dict) and _MARKER in e.get("command", ""))]
    for hook_name in _CURSOR_HOOKS:
        if not remove:
            hooks.setdefault(hook_name, []).append(
                {"command": _cmd("--cursor_hook", hook_name, '{\\"continue\\":true}')})
    changed = _save(p, cfg)
    if changed and not quiet:
        print(f"  Cursor hooks {'removed' if remove else 'installed'}: {p}")


# ── Codex CLI (~/.codex/config.toml) ─────────────────────────────────────────

def _install_codex(remove: bool = False, quiet: bool = False) -> None:
    p = Path.home() / ".codex" / "config.toml"
    existing = p.read_text(encoding="utf-8") if p.exists() else ""
    lines, out, skip = existing.splitlines(), [], False
    for ln in lines:
        if ln.strip() == "# >>> jarvis-guardian":
            skip = True
            continue
        if ln.strip() == "# <<< jarvis-guardian":
            skip = False
            continue
        if not skip:
            out.append(ln)
    body = "\n".join(out).rstrip()
    if not remove:
        # PostToolUse uses the array-of-tables form (matcher + command) per
        # Codex's documented generic hook-event schema, distinct from the
        # flat before_shell_exec/before_file_write shortcut keys above.
        # NOTE: unverified against a real Codex CLI install — the docs for
        # this schema were inconsistent across sources when this was written.
        block = (
            "# >>> jarvis-guardian\n[hooks]\n"
            f'before_shell_exec = {json.dumps(_cmd("--codex_hook", "preShellExec", "{}"))}\n'
            f'before_file_write = {json.dumps(_cmd("--codex_hook", "preFileWrite", "{}"))}\n'
            "\n[[hooks.PostToolUse]]\n"
            'matcher = ".*"\n'
            "\n[[hooks.PostToolUse.hooks]]\n"
            'type = "command"\n'
            f'command = {json.dumps(_cmd("--codex_hook", "PostToolUse", "{}"))}\n'
            "# <<< jarvis-guardian"
        )
        body = (body + "\n\n" + block) if body else block
    new_text = body + "\n"
    changed = not p.exists() or p.read_text(encoding="utf-8") != new_text
    if changed:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(new_text, encoding="utf-8")
    if changed and not quiet:
        print(f"  Codex CLI hooks {'removed' if remove else 'installed'}: {p}")


# ── Public commands ──────────────────────────────────────────────────────────

def _targets(target: str) -> list[str]:
    parts = [t.strip().lower() for t in (target or "all").split(",") if t.strip()]
    return ["claude", "cursor", "codex"] if "all" in parts else parts


def cmd_guard(target: str) -> int:
    from jarvis_guardian.cli._server import is_configured
    print("Jarvis Guardian — installing IDE hooks (global)")
    for t in _targets(target):
        if t == "claude":
            _install_claude()
        elif t == "cursor":
            _install_cursor()
        elif t == "codex":
            _install_codex()
        else:
            print(f"  Unknown target: {t}")
    print("Done. Restart your IDE to load the hooks.")
    if not is_configured():
        print("\n⚠  Not configured yet. Run: jarvis-guardian --configure")
    return 0


def ensure_guard(target: str = "all") -> None:
    """Silent, idempotent re-assert of the IDE hooks — used by the tray's
    periodic self-heal so hooks that an IDE update/reinstall stripped come
    back without the user having to run --guard again."""
    for t in _targets(target):
        try:
            if t == "claude":
                _install_claude(quiet=True)
            elif t == "cursor":
                _install_cursor(quiet=True)
            elif t == "codex":
                _install_codex(quiet=True)
        except Exception:
            pass


def cmd_unguard(target: str) -> int:
    print("Jarvis Guardian — removing IDE hooks")
    for t in _targets(target):
        if t == "claude":
            _install_claude(remove=True)
        elif t == "cursor":
            _install_cursor(remove=True)
        elif t == "codex":
            _install_codex(remove=True)
    return 0
