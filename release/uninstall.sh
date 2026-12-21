#!/usr/bin/env bash
# =============================================================================
# Jarvis Guardian — macOS / Linux uninstaller
# =============================================================================
# Usage:
#   ./uninstall.sh           # remove binary + hooks, keep ~/.jarvis_guardian/
#   ./uninstall.sh --purge   # also remove ~/.jarvis_guardian/
# =============================================================================
set -euo pipefail

PURGE=0
for arg in "$@"; do
    [ "$arg" = "--purge" ] && PURGE=1
done

INSTALL_DIR="$HOME/.local/bin"
JG_DIR="$HOME/.jarvis_guardian"
BINARY_NAME="jarvis-guardian"
LOG="$JG_DIR/uninstall.log"

RED='\033[0;31m'; GREEN='\033[0;32m'; YELLOW='\033[1;33m'; CYAN='\033[0;36m'; NC='\033[0m'
info()  { printf "${CYAN}[jarvis-guardian]${NC} %s\n" "$*"; }
ok()    { printf "${GREEN}[removed]${NC} %s\n" "$*"; }
warn()  { printf "${YELLOW}[warn]${NC} %s\n" "$*"; }
noop()  { printf "  (not found, skipping) %s\n" "$*"; }

mkdir -p "$JG_DIR" 2>/dev/null || true
touch "$LOG" 2>/dev/null || true
echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] Uninstall started (purge=$PURGE)" >> "$LOG"

# =============================================================================
# 1. Remove binary
# =============================================================================
info "Removing binary..."

for dir in "$INSTALL_DIR" "/usr/local/bin" "/opt/homebrew/bin"; do
    if [ -f "$dir/$BINARY_NAME" ]; then
        rm -f "$dir/$BINARY_NAME"
        ok "$dir/$BINARY_NAME"
        echo "[$(date -u +%Y-%m-%dT%H:%M:%SZ)] Removed binary: $dir/$BINARY_NAME" >> "$LOG"
    fi
done

# =============================================================================
# 2. Remove IDE hooks (back up originals first)
# =============================================================================

_backup() {
    local f="$1"
    if [ -f "$f" ] && [ ! -f "${f}.jg-backup" ]; then
        cp "$f" "${f}.jg-backup"
        info "Backed up: ${f}.jg-backup"
    fi
}

# ── Claude Code ───────────────────────────────────────────────────────────────
remove_claude_hooks() {
    local settings="$HOME/.claude/settings.json"
    if [ ! -f "$settings" ]; then
        noop "~/.claude/settings.json"
        return 0
    fi
    info "Removing Claude Code hooks..."
    _backup "$settings"
    python3 - "$settings" <<'PYEOF' && ok "Claude Code hooks removed from $settings" || warn "Could not update $settings"
import json, sys

path = sys.argv[1]
try:
    with open(path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
except Exception:
    print("could not read — skipping", file=sys.stderr)
    sys.exit(0)

hooks = cfg.get("hooks", {})
changed = False

for hook_key in list(hooks.keys()):
    entries = hooks[hook_key]
    if not isinstance(entries, list):
        continue
    new_entries = []
    for entry in entries:
        if not isinstance(entry, dict):
            new_entries.append(entry)
            continue
        inner = entry.get("hooks", [])
        if isinstance(inner, list):
            filtered = [h for h in inner
                        if not (isinstance(h, dict) and "jarvis-guardian" in h.get("command", ""))]
            if len(filtered) != len(inner):
                changed = True
            if filtered:
                new_entries.append({**entry, "hooks": filtered})
        else:
            new_entries.append(entry)
    hooks[hook_key] = new_entries

if changed:
    cfg["hooks"] = hooks
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
PYEOF
}

# ── Cursor ────────────────────────────────────────────────────────────────────
remove_cursor_hooks() {
    local hooks_file="$HOME/.cursor/hooks.json"
    if [ ! -f "$hooks_file" ]; then
        noop "~/.cursor/hooks.json"
        return 0
    fi
    info "Removing Cursor hooks..."
    _backup "$hooks_file"
    python3 - "$hooks_file" <<'PYEOF' && ok "Cursor hooks removed from $hooks_file" || warn "Could not update $hooks_file"
import json, sys

path = sys.argv[1]
try:
    with open(path, "r", encoding="utf-8") as fh:
        cfg = json.load(fh)
except Exception:
    sys.exit(0)

hooks = cfg.get("hooks", {})
changed = False

for hook_key in list(hooks.keys()):
    entries = hooks[hook_key]
    if not isinstance(entries, list):
        continue
    new_entries = [e for e in entries
                   if not (isinstance(e, dict) and "jarvis-guardian" in e.get("command", ""))]
    if len(new_entries) != len(entries):
        changed = True
    hooks[hook_key] = new_entries

if changed:
    cfg["hooks"] = hooks
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
PYEOF
}

# ── Codex CLI ─────────────────────────────────────────────────────────────────
remove_codex_hooks() {
    local config_file="$HOME/.codex/config.toml"
    if [ ! -f "$config_file" ]; then
        noop "~/.codex/config.toml"
        return 0
    fi
    if ! grep -q "jarvis-guardian" "$config_file"; then
        noop "~/.codex/config.toml (no jarvis-guardian entries)"
        return 0
    fi
    info "Removing Codex CLI hooks..."
    _backup "$config_file"
    python3 - "$config_file" <<'PYEOF' && ok "Codex CLI hooks removed from $config_file" || warn "Could not update $config_file"
import re, sys

path = sys.argv[1]
try:
    text = open(path, encoding="utf-8").read()
except OSError:
    sys.exit(0)

# Remove lines containing jarvis-guardian within [hooks] section
lines = text.splitlines(keepends=True)
new_lines = [l for l in lines if "jarvis-guardian" not in l]
open(path, "w", encoding="utf-8").writelines(new_lines)
PYEOF
}

remove_claude_hooks || true
remove_cursor_hooks || true
remove_codex_hooks  || true

# Remove PATH additions from shell rc files
info "Removing PATH entries from shell rc files..."
for rc in "$HOME/.bashrc" "$HOME/.zshrc" "$HOME/.profile"; do
    if [ -f "$rc" ] && grep -q "jarvis-guardian installer" "$rc"; then
        python3 - "$rc" <<'PYEOF'
import sys
path = sys.argv[1]
lines = open(path, encoding="utf-8").read().splitlines(keepends=True)
new_lines = []
skip_next = 0
for i, line in enumerate(lines):
    if "jarvis-guardian installer" in line:
        # Remove the blank line before this comment too if present
        if new_lines and new_lines[-1].strip() == "":
            new_lines.pop()
        skip_next = 1
        continue
    if skip_next and line.strip().startswith("export PATH") and ".local/bin" in line:
        skip_next = 0
        continue
    skip_next = 0
    new_lines.append(line)
open(path, "w", encoding="utf-8").writelines(new_lines)
PYEOF
        ok "Removed PATH entry from $rc"
    fi
done

# =============================================================================
# 3. Remove ~/.jarvis_guardian/ if --purge
# =============================================================================
if [ "$PURGE" = "1" ]; then
    if [ -d "$JG_DIR" ]; then
        rm -rf "$JG_DIR"
        ok "Removed $JG_DIR (purge)"
    fi
else
    info "User data preserved at $JG_DIR (run with --purge to delete)"
fi

echo ""
ok "===== Jarvis Guardian uninstall complete ====="
echo ""
