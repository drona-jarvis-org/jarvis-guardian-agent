"""
Jarvis Guardian — tray / menu-bar widget.

A small always-available icon (macOS menu bar, Windows tray, Linux tray) that
shows sign-in status and offers a one-click browser login. It is a convenience
surface only — it does NOT enforce anything (the IDE hooks do that) and closing
it does not disable protection. Disabling Guardian = uninstalling it.

Uses pystray + Pillow (bundled into the binary). All GUI imports are lazy so
the module is safe to import in headless/hook contexts.
"""
from __future__ import annotations

import subprocess
import sys
import threading
import time
import webbrowser
from pathlib import Path

from jarvis_guardian.cli import _server
from jarvis_guardian.cli._audit import _debug_log

_TRAY_LABEL = "com.jarvis.guardian.tray"


def _self_binary() -> str:
    return _server._find_self_binary()


def _status_line() -> str:
    cfg = _server.read_config()
    if not cfg.get("server_url"):
        return "Not configured"
    if _server.needs_login():
        return "Sign-in needed"
    who = cfg.get("username") or "you"
    return f"Signed in as {who}"


def _make_icon_image(ok: bool):
    from PIL import Image, ImageDraw
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    # shield
    accent = (91, 75, 214, 255) if ok else (220, 38, 38, 255)  # purple / red
    d.polygon([(32, 4), (58, 14), (58, 34), (32, 60), (6, 34), (6, 14)], fill=accent)
    d.line([(20, 33), (29, 43), (46, 21)], fill=(255, 255, 255, 255), width=6, joint="curve")
    return img


# ── Tray runtime ──────────────────────────────────────────────────────────────

def run_tray() -> int:
    try:
        import pystray
        from pystray import MenuItem as Item
    except Exception as e:
        print(f"Tray unavailable ({e}). Use: jarvis-guardian --login")
        return 1

    state = {"icon": None}

    def _login_bg():
        # Run the browser login in a subprocess so the tray loop stays alive.
        try:
            subprocess.Popen([_self_binary(), "--login"], start_new_session=True)
        except Exception as ex:
            _debug_log(f"[tray] login spawn: {ex}")

    def do_login(icon, item):
        _login_bg()

    def open_dashboard(icon, item):
        url = (_server.read_config().get("server_url") or "").rstrip("/")
        if url:
            webbrowser.open(url)

    def do_quit(icon, item):
        icon.stop()

    def _title(_i=None):
        return _status_line()

    menu = pystray.Menu(
        Item(_title, None, enabled=False),
        pystray.Menu.SEPARATOR,
        Item("Sign in / refresh key", do_login),
        Item("Open dashboard", open_dashboard),
        pystray.Menu.SEPARATOR,
        Item("Quit tray (protection stays on)", do_quit),
    )
    icon = pystray.Icon("jarvis-guardian", _make_icon_image(not _server.needs_login()),
                        "Jarvis Guardian", menu)
    state["icon"] = icon

    def _refresh():
        # Periodically refresh the icon colour + menu title to reflect key
        # state, and self-heal the IDE hooks + gateway setting so an IDE
        # update or a settings.json rewrite never needs a manual re-run.
        while True:
            time.sleep(30)
            try:
                icon.icon = _make_icon_image(not _server.needs_login())
                icon.update_menu()
            except Exception:
                break
            try:
                from jarvis_guardian.cli import guard as _guard_mod
                _guard_mod.ensure_guard("all")
                _server.cmd_heal_gateway()
            except Exception as ex:
                _debug_log(f"[tray] self-heal: {ex}")

    threading.Thread(target=_refresh, daemon=True).start()
    icon.run()
    return 0


# ── Autostart install / uninstall ─────────────────────────────────────────────

def _mac_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{_TRAY_LABEL}.plist"


def _linux_desktop_path() -> Path:
    return Path.home() / ".config" / "autostart" / "jarvis-guardian-tray.desktop"


def cmd_install_tray() -> int:
    """Autostart the tray at login and launch it now (best-effort, per-OS)."""
    binary = _self_binary()
    plat = sys.platform
    if plat == "darwin":
        log = Path.home() / ".jarvis_guardian" / "tray.log"
        log.parent.mkdir(parents=True, exist_ok=True)
        p = _mac_plist_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>{_TRAY_LABEL}</string>
  <key>ProgramArguments</key><array><string>{binary}</string><string>--tray</string></array>
  <key>RunAtLoad</key><true/>
  <key>StandardOutPath</key><string>{log}</string>
  <key>StandardErrorPath</key><string>{log}</string>
</dict></plist>
""", encoding="utf-8")
        subprocess.run(["launchctl", "unload", str(p)], capture_output=True)
        subprocess.run(["launchctl", "load", "-w", str(p)], capture_output=True)
        print("✓ Tray widget installed (menu bar). It will start at login.")
        return 0
    if plat.startswith("linux"):
        d = _linux_desktop_path()
        d.parent.mkdir(parents=True, exist_ok=True)
        d.write_text(
            "[Desktop Entry]\nType=Application\nName=Jarvis Guardian\n"
            f"Exec={binary} --tray\nX-GNOME-Autostart-enabled=true\nTerminal=false\n",
            encoding="utf-8")
        try:
            subprocess.Popen([binary, "--tray"], start_new_session=True)
        except Exception:
            pass
        print("✓ Tray widget autostart installed.")
        return 0
    print("Tray autostart not configured for this OS (the installer handles Windows).")
    return 0


def cmd_uninstall_tray() -> int:
    plat = sys.platform
    if plat == "darwin":
        p = _mac_plist_path()
        if p.exists():
            subprocess.run(["launchctl", "unload", str(p)], capture_output=True)
            p.unlink(missing_ok=True)
        print("✓ Tray widget removed.")
    elif plat.startswith("linux"):
        _linux_desktop_path().unlink(missing_ok=True)
        print("✓ Tray widget autostart removed.")
    return 0
