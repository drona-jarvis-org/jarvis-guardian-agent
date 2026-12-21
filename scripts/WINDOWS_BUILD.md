# Building the Windows client + publishing it

A Windows `.exe` **must be built on Windows** (PyInstaller can't cross-compile).
Run these steps once on the Windows box; after that the download page serves it.

## 1. Prereqs on the Windows box
- **Python 3.11+** (64-bit) with `pip` on PATH — https://www.python.org/downloads/windows/
  (tick "Add python.exe to PATH" in the installer).
- This repo (`jarvis_guardian/`) copied to the box — via `git clone`, `scp`, or RDP copy-paste.

## 2. Build (and optionally upload in one go)
Open **PowerShell**, `cd` into the repo root, then:

```powershell
# build only:
.\scripts\build_windows.ps1

# build AND publish to your Jarvis Server (recommended):
.\scripts\build_windows.ps1 -Server "https://your-jarvis-server" -ApiKey "jgk_ADMIN_KEY" -Version "2.0.0"
```

- The `.exe` lands at `dist\jarvis-guardian.exe`.
- `-ApiKey` must be an **admin** api-key. Get one by signing in as an admin
  (`jarvis-guardian --login`, then read `~/.jarvis_guardian/config.json`), or
  mint one from the dashboard.

## 3. If you'd rather upload manually
```powershell
curl.exe -s -X POST "https://your-jarvis-server/api/v1/install/upload" `
  -H "X-API-Key: jgk_ADMIN_KEY" `
  -F "os=windows" -F "version=2.0.0" `
  -F "file=@dist\jarvis-guardian.exe;filename=jarvis-guardian.exe"
```

## 4. Verify
Open `https://your-jarvis-server/download` — the **Windows** card should now show
the version and a working "Download for Windows" button. That button serves
`install-jarvis-guardian.ps1` (server URL already baked in). End users just:

1. Download it, right-click → **Run with PowerShell**.
2. It downloads `jarvis-guardian.exe`, wires the IDE hooks, installs the tray,
   and opens the browser to sign in.

## Notes
- The Windows tray uses pystray's native Win32 backend (no extra runtime).
- Uninstall on Windows: `jarvis-guardian --uninstall` (removes hooks, tray,
  binary, and config). Disabling Guardian = uninstalling it.
- The shipped artifact is a PyInstaller one-file `.exe`: it contains only
  compiled bytecode, no `.py` source. For stronger tamper-resistance you can add
  PyArmor before the PyInstaller step (optional; not required to ship).
