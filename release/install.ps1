#Requires -Version 5.1
# =============================================================================
# Jarvis Guardian — Windows PowerShell installer
# =============================================================================
# Usage:
#   .\install.ps1
#
# Environment variable overrides (skip interactive prompts):
#   JARVIS_LLM_BACKEND          litellm | ollama  (default: litellm)
#   JARVIS_LITELLM_BASE_URL     e.g. https://my-litellm.example.com
#   JARVIS_LITELLM_MODEL        e.g. gpt-4o
#   JARVIS_LITELLM_API_KEY      your API key
#   JARVIS_OLLAMA_BASE_URL      default: http://127.0.0.1:11434
#   JARVIS_OLLAMA_MODEL         default: qwen3:4b
# =============================================================================
[CmdletBinding()]
param()

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

# ── Paths ────────────────────────────────────────────────────────────────────
$InstallDir = Join-Path $env:LOCALAPPDATA "jarvis-guardian\bin"
$JgDir      = Join-Path $env:USERPROFILE ".jarvis_guardian"
$LogFile    = Join-Path $JgDir "install.log"
$ScriptDir  = Split-Path -Parent $MyInvocation.MyCommand.Path
$BinaryName = "jarvis-guardian.exe"
$GithubUrl  = "https://github.com/drona-jarvis-org/jarvis-graphify-releases/releases/latest"

# ── Helpers ──────────────────────────────────────────────────────────────────
function Write-Info  { param($Msg) Write-Host "[jarvis-guardian] $Msg" -ForegroundColor Cyan }
function Write-Ok    { param($Msg) Write-Host "[ok] $Msg"              -ForegroundColor Green }
function Write-Warn  { param($Msg) Write-Host "[warn] $Msg"            -ForegroundColor Yellow }
function Write-ErrLog {
    param($Msg)
    Write-Host "[error] $Msg" -ForegroundColor Red
    $ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
    Add-Content -Path $LogFile -Value "[$ts] ERROR: $Msg" -Encoding UTF8 -ErrorAction SilentlyContinue
}

function Ensure-Dir { param($Path) if (-not (Test-Path $Path)) { New-Item -ItemType Directory -Path $Path -Force | Out-Null } }

# ── Init log ─────────────────────────────────────────────────────────────────
Ensure-Dir $JgDir
$ts = (Get-Date).ToUniversalTime().ToString("yyyy-MM-ddTHH:mm:ssZ")
Add-Content -Path $LogFile -Value "[$ts] Install started" -Encoding UTF8 -ErrorAction SilentlyContinue

# =============================================================================
# 1. Binary install
# =============================================================================
Write-Info "Installing jarvis-guardian binary..."

Ensure-Dir $InstallDir

$LocalBinary = Join-Path $ScriptDir $BinaryName
$DestBinary  = Join-Path $InstallDir $BinaryName

if (Test-Path $LocalBinary) {
    Copy-Item $LocalBinary $DestBinary -Force
    Write-Ok "Binary installed to $DestBinary"
} else {
    Write-Warn "Binary not found next to install.ps1."
    Write-Host "`n  Download the Windows binary from:"   -ForegroundColor Cyan
    Write-Host "  $GithubUrl" -ForegroundColor Cyan
    Write-Host "`n  Then place it as: $DestBinary`n"
}

# ── Verify ────────────────────────────────────────────────────────────────────
if (Test-Path $DestBinary) {
    try {
        $ver = & $DestBinary --version 2>&1
        Write-Ok "Binary verified: $ver"
    } catch {
        Write-Warn "Binary exists but --version failed (may still work for hooks)"
    }
}

# ── Add to user PATH ──────────────────────────────────────────────────────────
$UserPath = [Environment]::GetEnvironmentVariable("PATH", "User")
if ($UserPath -notlike "*$InstallDir*") {
    [Environment]::SetEnvironmentVariable("PATH", "$InstallDir;$UserPath", "User")
    Write-Ok "Added $InstallDir to user PATH"
    $env:PATH = "$InstallDir;$env:PATH"
}

# =============================================================================
# 2. LLM configuration
# =============================================================================
Write-Info "Configuring LLM backend..."

$Backend        = $env:JARVIS_LLM_BACKEND
$LiteLlmBaseUrl = $env:JARVIS_LITELLM_BASE_URL
$LiteLlmModel   = $env:JARVIS_LITELLM_MODEL
$LiteLlmApiKey  = $env:JARVIS_LITELLM_API_KEY
$OllamaBaseUrl  = if ($env:JARVIS_OLLAMA_BASE_URL) { $env:JARVIS_OLLAMA_BASE_URL } else { "http://127.0.0.1:11434" }
$OllamaModel    = if ($env:JARVIS_OLLAMA_MODEL)    { $env:JARVIS_OLLAMA_MODEL }    else { "qwen3:4b" }

if (-not $Backend) {
    Write-Host "`nSelect LLM backend:"
    Write-Host "  1) litellm  (OpenAI-compatible API — recommended for teams)"
    Write-Host "  2) ollama   (local inference — no API key needed)"
    $choice = Read-Host "Choice [1/2, default 1]"
    $Backend = if ($choice -eq "2" -or $choice -eq "ollama") { "ollama" } else { "litellm" }
}

if ($Backend -eq "litellm") {
    if (-not $LiteLlmBaseUrl) { $LiteLlmBaseUrl = Read-Host "LiteLLM base URL (e.g. https://my-litellm.example.com)" }
    if (-not $LiteLlmModel)   { $m = Read-Host "Model name [default: gpt-4o]"; $LiteLlmModel = if ($m) { $m } else { "gpt-4o" } }
    if (-not $LiteLlmApiKey)  { $LiteLlmApiKey = Read-Host "API key (leave blank to set via JARVIS_LITELLM_API_KEY)" }
} else {
    if (-not $env:JARVIS_OLLAMA_BASE_URL) {
        $u = Read-Host "Ollama base URL [default: http://127.0.0.1:11434]"
        if ($u) { $OllamaBaseUrl = $u }
    }
    if (-not $env:JARVIS_OLLAMA_MODEL) {
        $m = Read-Host "Ollama model [default: qwen3:4b]"
        if ($m) { $OllamaModel = $m }
    }
}

# ── Write cursor_gate_config.json ─────────────────────────────────────────────
$GateConfig = Join-Path $JgDir "cursor_gate_config.json"

$sensitivePatterns = @(
    '(^|[/\\])\.env(\.|$)',
    '(^|[/\\])\.env$',
    '\.pem$',
    'id_(rsa|dsa|ecdsa|ed25519)$',
    '\.ppk$',
    '(^|[/\\])\.aws[/\\](credentials|config)$',
    'credentials\.json$',
    'secrets\.json$',
    '\.p12$',
    '\.pfx$',
    '\.jks$',
    'keystore\.',
    '\.key$',
    'service[_-]?account.*\.json$',
    'auth\.json$'
)

try {
    if (Test-Path $GateConfig) {
        $cfg = Get-Content $GateConfig -Raw -Encoding UTF8 | ConvertFrom-Json
    } else {
        $cfg = [PSCustomObject]@{}
    }
} catch {
    $cfg = [PSCustomObject]@{}
}

# Build config object using ordered hashtable for stable output
$newCfg = [ordered]@{
    backend = $Backend
}

if ($Backend -eq "litellm") {
    $llmBlock = [ordered]@{
        base_url = $LiteLlmBaseUrl
        model    = $LiteLlmModel
    }
    if ($LiteLlmApiKey) { $llmBlock["api_key"] = $LiteLlmApiKey }
    $newCfg["litellm"] = $llmBlock
    $newCfg["ollama"]  = [ordered]@{
        base_url = "http://127.0.0.1:11434"
        model    = "qwen3:4b"
    }
} else {
    $newCfg["ollama"] = [ordered]@{
        base_url = $OllamaBaseUrl
        model    = $OllamaModel
    }
    $newCfg["litellm"] = [ordered]@{
        base_url = ""
        model    = "gpt-4o"
    }
}

$newCfg["intercept"] = [ordered]@{
    hosts             = @("claude.ai")
    chat_path_suffix  = "/completion"
    chat_path_prefix  = "/api/organizations/"
    upload_path_suffix = "upload-file"
}

$newCfg["sensitive_files"] = [ordered]@{
    patterns       = $sensitivePatterns
    detected_paths = @()
}

try {
    $newCfg | ConvertTo-Json -Depth 10 | Set-Content -Path $GateConfig -Encoding UTF8
    Write-Ok "Gate config written to $GateConfig"
} catch {
    Write-ErrLog "Failed to write $GateConfig : $_"
}

# =============================================================================
# 3. Copy prompt files
# =============================================================================
Write-Info "Installing prompt files..."

@("jarvis_guardian_obligations.txt", "jarvis_guardian_prompt_optimizer.txt") | ForEach-Object {
    $src = Join-Path $ScriptDir "prompts\$_"
    $dst = Join-Path $JgDir $_
    if (Test-Path $src) {
        try { Copy-Item $src $dst -Force; Write-Ok "Copied $_ to $JgDir\" }
        catch { Write-ErrLog "Could not copy ${_}: $_" }
    } else {
        Write-Warn "Prompt file not found: $src (skipping)"
    }
}

# =============================================================================
# 4. IDE hook installation
# =============================================================================

function Get-JgCmd {
    param([string]$HookFlag, [string]$HookName)
    $jgExe  = $DestBinary.Replace('\', '/')
    $cfgPath = $GateConfig.Replace('\', '/')
    $oblPath = (Join-Path $JgDir "jarvis_guardian_obligations.txt").Replace('\', '/')
    $optPath = (Join-Path $JgDir "jarvis_guardian_prompt_optimizer.txt").Replace('\', '/')
    return "powershell -NonInteractive -Command `"& '$jgExe' --cursor_gate_config '$cfgPath' --obligation_file_path '$oblPath' --optimizer_system_path '$optPath' $HookFlag $HookName`""
}

# ── Claude Code (%APPDATA%\.claude\settings.json) ─────────────────────────────
$ClaudeDir     = Join-Path $env:APPDATA ".claude"
$ClaudeSettings = Join-Path $ClaudeDir "settings.json"

if (Test-Path $ClaudeDir) {
    Write-Info "Installing Claude Code hooks..."
    try {
        $upsCmd = Get-JgCmd "--claude_hook" "UserPromptSubmit"
        $ptuCmd = Get-JgCmd "--claude_hook" "PreToolUse"

        if (Test-Path $ClaudeSettings) {
            $claudeCfg = Get-Content $ClaudeSettings -Raw -Encoding UTF8 | ConvertFrom-Json
        } else {
            $claudeCfg = [PSCustomObject]@{}
        }

        if (-not (Get-Member -InputObject $claudeCfg -Name "hooks" -MemberType NoteProperty)) {
            $claudeCfg | Add-Member -MemberType NoteProperty -Name "hooks" -Value ([PSCustomObject]@{})
        }

        $hooksObj = $claudeCfg.hooks

        foreach ($hookKey in @("UserPromptSubmit", "PreToolUse")) {
            $cmd = if ($hookKey -eq "UserPromptSubmit") { $upsCmd } else { $ptuCmd }
            $entry = [PSCustomObject]@{
                hooks = @([PSCustomObject]@{ type = "command"; command = $cmd })
            }
            if (-not (Get-Member -InputObject $hooksObj -Name $hookKey -MemberType NoteProperty)) {
                $hooksObj | Add-Member -MemberType NoteProperty -Name $hookKey -Value @($entry)
            }
        }

        $claudeCfg | ConvertTo-Json -Depth 10 | Set-Content -Path $ClaudeSettings -Encoding UTF8
        Write-Ok "Claude Code hooks installed in $ClaudeSettings"
    } catch {
        Write-ErrLog "Failed to install Claude Code hooks: $_"
    }
} else {
    Write-Info "%APPDATA%\.claude\ not found — skipping Claude Code hooks"
}

# ── Cursor (%APPDATA%\.cursor\hooks.json) ─────────────────────────────────────
$CursorDir   = Join-Path $env:APPDATA ".cursor"
$CursorHooks = Join-Path $CursorDir "hooks.json"

if (Test-Path $CursorDir) {
    Write-Info "Installing Cursor hooks..."
    try {
        $bspCmd = Get-JgCmd "--cursor_hook" "beforeSubmitPrompt"
        $ptuCmd = Get-JgCmd "--cursor_hook" "preToolUse"
        $bseCmd = Get-JgCmd "--cursor_hook" "beforeShellExecution"

        if (Test-Path $CursorHooks) {
            $cursorCfg = Get-Content $CursorHooks -Raw -Encoding UTF8 | ConvertFrom-Json
        } else {
            $cursorCfg = [PSCustomObject]@{ version = 1; hooks = [PSCustomObject]@{} }
        }

        if (-not (Get-Member -InputObject $cursorCfg -Name "hooks" -MemberType NoteProperty)) {
            $cursorCfg | Add-Member -MemberType NoteProperty -Name "hooks" -Value ([PSCustomObject]@{})
        }

        $hooksObj = $cursorCfg.hooks

        $hookDefs = @{
            "beforeSubmitPrompt"   = $bspCmd
            "preToolUse"           = $ptuCmd
            "beforeShellExecution" = $bseCmd
        }

        foreach ($hk in $hookDefs.Keys) {
            if (-not (Get-Member -InputObject $hooksObj -Name $hk -MemberType NoteProperty)) {
                $hooksObj | Add-Member -MemberType NoteProperty -Name $hk -Value @(
                    [PSCustomObject]@{ command = $hookDefs[$hk] }
                )
            }
        }

        $cursorCfg | ConvertTo-Json -Depth 10 | Set-Content -Path $CursorHooks -Encoding UTF8
        Write-Ok "Cursor hooks installed in $CursorHooks"
    } catch {
        Write-ErrLog "Failed to install Cursor hooks: $_"
    }
} else {
    Write-Info "%APPDATA%\.cursor\ not found — skipping Cursor hooks"
}

# ── Codex CLI (%USERPROFILE%\.codex\config.toml) ─────────────────────────────
$CodexDir    = Join-Path $env:USERPROFILE ".codex"
$CodexConfig = Join-Path $CodexDir "config.toml"

if (Test-Path $CodexDir) {
    Write-Info "Installing Codex CLI hooks..."
    try {
        $codexCmd = Get-JgCmd "--codex_hook" "beforeSubmitPrompt"
        if (Test-Path $CodexConfig) {
            $existing = Get-Content $CodexConfig -Raw -Encoding UTF8
            if ($existing -like "*jarvis-guardian*") {
                Write-Info "Codex hooks already present in $CodexConfig"
            } else {
                Add-Content -Path $CodexConfig -Value "`r`n# Jarvis Guardian hooks`r`n[hooks]`r`nbefore_submit_prompt = `"$codexCmd`"" -Encoding UTF8
                Write-Ok "Codex CLI hooks added to $CodexConfig"
            }
        } else {
            Set-Content -Path $CodexConfig -Value "# Jarvis Guardian hooks`r`n[hooks]`r`nbefore_submit_prompt = `"$codexCmd`"" -Encoding UTF8
            Write-Ok "Codex CLI config created at $CodexConfig"
        }
    } catch {
        Write-ErrLog "Failed to install Codex hooks: $_"
    }
} else {
    Write-Info "%USERPROFILE%\.codex\ not found — skipping Codex CLI hooks"
}

# =============================================================================
# Done
# =============================================================================
Write-Host ""
Write-Ok "===== Jarvis Guardian installation complete ====="
Write-Host ""
Write-Info "Binary:   $DestBinary"
Write-Info "Config:   $GateConfig"
Write-Info "Prompts:  $JgDir\"
Write-Info "Log:      $LogFile"
Write-Host ""
Write-Info "Test the install:  jarvis-guardian --version"
Write-Host ""
