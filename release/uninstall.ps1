#Requires -Version 5.1
# =============================================================================
# Jarvis Guardian — Windows PowerShell uninstaller
# =============================================================================
# Usage:
#   .\uninstall.ps1           # remove binary + hooks, keep %USERPROFILE%\.jarvis_guardian\
#   .\uninstall.ps1 -Purge    # also remove %USERPROFILE%\.jarvis_guardian\
# =============================================================================
[CmdletBinding()]
param(
    [switch]$Purge
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Continue"

$InstallDir  = Join-Path $env:LOCALAPPDATA "jarvis-guardian\bin"
$JgDir       = Join-Path $env:USERPROFILE ".jarvis_guardian"
$LogFile     = Join-Path $JgDir "uninstall.log"
$BinaryName  = "jarvis-guardian.exe"

function Write-Info  { param($Msg) Write-Host "[jarvis-guardian] $Msg" -ForegroundColor Cyan }
function Write-Ok    { param($Msg) Write-Host "[removed] $Msg"         -ForegroundColor Green }
function Write-Warn  { param($Msg) Write-Host "[warn] $Msg"            -ForegroundColor Yellow }
function Write-Noop  { param($Msg) Write-Host "  (not found) $Msg" }

if (Test-Path $JgDir) {
    $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    Add-Content -Path $LogFile -Value "[$ts] Uninstall started (purge=$Purge)" -Encoding UTF8 -ErrorAction SilentlyContinue
}

function Backup-File {
    param([string]$Path)
    $backup = "$Path.jg-backup"
    if ((Test-Path $Path) -and -not (Test-Path $backup)) {
        Copy-Item $Path $backup -Force
        Write-Info "Backed up: $backup"
    }
}

# =============================================================================
# 1. Remove binary
# =============================================================================
Write-Info "Removing binary..."

$DestBinary = Join-Path $InstallDir $BinaryName
if (Test-Path $DestBinary) {
    Remove-Item $DestBinary -Force
    Write-Ok $DestBinary
} else {
    Write-Noop $DestBinary
}

# ── Remove from user PATH ─────────────────────────────────────────────────────
$UserPath = [Environment]::GetEnvironmentVariable("PATH", "User")
if ($UserPath -like "*$InstallDir*") {
    $NewPath = ($UserPath -split ";" | Where-Object { $_ -ne $InstallDir }) -join ";"
    [Environment]::SetEnvironmentVariable("PATH", $NewPath, "User")
    Write-Ok "Removed $InstallDir from user PATH"
}

# =============================================================================
# 2. Remove IDE hooks
# =============================================================================

# ── Claude Code ───────────────────────────────────────────────────────────────
$ClaudeSettings = Join-Path $env:APPDATA ".claude\settings.json"
if (Test-Path $ClaudeSettings) {
    Write-Info "Removing Claude Code hooks..."
    Backup-File $ClaudeSettings
    try {
        $cfg = Get-Content $ClaudeSettings -Raw -Encoding UTF8 | ConvertFrom-Json
        $hooks = $cfg.hooks
        if ($hooks) {
            foreach ($hookKey in @("UserPromptSubmit", "PreToolUse")) {
                if (Get-Member -InputObject $hooks -Name $hookKey -MemberType NoteProperty) {
                    $entries = @($hooks.$hookKey)
                    $newEntries = @()
                    foreach ($entry in $entries) {
                        $innerHooks = @($entry.hooks)
                        $filtered = @($innerHooks | Where-Object {
                            -not ($_.command -like "*jarvis-guardian*")
                        })
                        if ($filtered.Count -gt 0) {
                            $newEntry = [PSCustomObject]@{ hooks = $filtered }
                            $newEntries += $newEntry
                        }
                    }
                    $hooks.$hookKey = $newEntries
                }
            }
        }
        $cfg | ConvertTo-Json -Depth 10 | Set-Content -Path $ClaudeSettings -Encoding UTF8
        Write-Ok "Claude Code hooks removed from $ClaudeSettings"
    } catch {
        Write-Warn "Could not update $ClaudeSettings : $_"
    }
} else {
    Write-Noop $ClaudeSettings
}

# ── Cursor ────────────────────────────────────────────────────────────────────
$CursorHooks = Join-Path $env:APPDATA ".cursor\hooks.json"
if (Test-Path $CursorHooks) {
    Write-Info "Removing Cursor hooks..."
    Backup-File $CursorHooks
    try {
        $cfg = Get-Content $CursorHooks -Raw -Encoding UTF8 | ConvertFrom-Json
        $hooks = $cfg.hooks
        if ($hooks) {
            foreach ($hk in @("beforeSubmitPrompt", "preToolUse", "beforeShellExecution")) {
                if (Get-Member -InputObject $hooks -Name $hk -MemberType NoteProperty) {
                    $filtered = @($hooks.$hk | Where-Object {
                        -not ($_.command -like "*jarvis-guardian*")
                    })
                    $hooks.$hk = $filtered
                }
            }
        }
        $cfg | ConvertTo-Json -Depth 10 | Set-Content -Path $CursorHooks -Encoding UTF8
        Write-Ok "Cursor hooks removed from $CursorHooks"
    } catch {
        Write-Warn "Could not update $CursorHooks : $_"
    }
} else {
    Write-Noop $CursorHooks
}

# ── Codex CLI ─────────────────────────────────────────────────────────────────
$CodexConfig = Join-Path $env:USERPROFILE ".codex\config.toml"
if (Test-Path $CodexConfig) {
    Write-Info "Removing Codex CLI hooks..."
    Backup-File $CodexConfig
    try {
        $content = Get-Content $CodexConfig -Raw -Encoding UTF8
        if ($content -like "*jarvis-guardian*") {
            $newContent = ($content -split "`n" | Where-Object {
                $_ -notlike "*jarvis-guardian*"
            }) -join "`n"
            Set-Content -Path $CodexConfig -Value $newContent -Encoding UTF8
            Write-Ok "Codex CLI hooks removed from $CodexConfig"
        } else {
            Write-Noop "$CodexConfig (no jarvis-guardian entries)"
        }
    } catch {
        Write-Warn "Could not update $CodexConfig : $_"
    }
} else {
    Write-Noop $CodexConfig
}

# =============================================================================
# 3. Purge user data
# =============================================================================
if ($Purge) {
    if (Test-Path $JgDir) {
        Remove-Item $JgDir -Recurse -Force
        Write-Ok "Removed $JgDir (purge)"
    }
} else {
    Write-Info "User data preserved at $JgDir (run with -Purge to delete)"
}

Write-Host ""
Write-Ok "===== Jarvis Guardian uninstall complete ====="
Write-Host ""
