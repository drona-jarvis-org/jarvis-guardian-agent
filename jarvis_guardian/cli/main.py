"""
Jarvis Guardian — CLI entry point (thin client for Jarvis Server).

Setup is just: point at a server and log in.
    jarvis-guardian --configure          # server URL + username + password → api_key
    jarvis-guardian --guard              # install IDE hooks (Claude, Cursor, Codex)
    jarvis-guardian --status             # show config + server reachability

Everything else (block / mask / check-file decisions, enable/disable, prompts,
model config) lives on the server. Guardian is globally enabled by default;
admins turn it on/off from the server UI.
"""
from __future__ import annotations

import argparse
import os
import sys

# One source of truth: the package __init__. Three separate literals is how
# this came to report 2.1.10 from --version while pip showed 1.0.0.
from jarvis_guardian import __version__


def main() -> None:
    parser = argparse.ArgumentParser(
        prog="jarvis-guardian",
        description="Jarvis Guardian — IDE security client for the Jarvis Server.",
    )
    # Hook dispatch (called by the IDE hook commands)
    parser.add_argument("--cursor_hook", metavar="HOOK_NAME", help="Run the named Cursor hook")
    parser.add_argument("--claude_hook", metavar="HOOK_NAME", help="Run the named Claude Code hook")
    parser.add_argument("--codex_hook", metavar="HOOK_NAME", help="Run the named Codex CLI hook")

    parser.add_argument("--version", action="store_true", help="Print version and exit")

    # Configuration (the only setup the client needs)
    parser.add_argument("--configure", action="store_true",
                        help="Configure the client: server URL + username + password → api_key.")
    parser.add_argument("--login", action="store_true",
                        help="Sign in via the browser and fetch your key automatically (no paste).")
    parser.add_argument("--set-server", metavar="URL",
                        help="Set the Jarvis Server URL in global config (used by the installer).")
    parser.add_argument("--server-url", metavar="URL", help="Server URL (for non-interactive --configure/--login)")
    parser.add_argument("--username", metavar="USER", help="Username (for non-interactive --configure)")
    parser.add_argument("--password", metavar="PASS", help="Password (for non-interactive --configure)")
    parser.add_argument("--status", action="store_true", help="Show client config + server reachability")
    parser.add_argument("--security-scan", nargs="?", const="", metavar="FOLDER",
                        help="Scan a project folder for secrets and sensitive "
                             "data, and publish the report on the server. "
                             "Defaults to the current directory.")
    parser.add_argument("--quiet", action="store_true",
                        help="With --security-scan: print only the report URL.")
    parser.add_argument("--configure-timeout", nargs="?", const="", metavar="SECONDS",
                        help="Set how long to wait on the Jarvis Server (default 600 = 10 min). "
                             "The IDE hook timeout is derived from it. Omit the value to show current timeouts.")
    parser.add_argument("--dialog-timeout", metavar="SECONDS", default="",
                        help="Seconds the review dialog waits for your choice (default 300). "
                             "Expiry counts as Stop, never as consent.")
    parser.add_argument("--enable-gateway", action="store_true",
                        help="Point Claude Code at the Jarvis masking gateway (seamless Mask & Proceed, "
                             "covers attached files too). Restart Claude Code after enabling.")
    parser.add_argument("--disable-gateway", action="store_true",
                        help="Stop routing Claude Code through the gateway; talk to Anthropic directly.")
    parser.add_argument("--install-watcher", action="store_true",
                        help="Install a launchd agent that self-heals the gateway setting if "
                             "Claude Code clears it (checks every 5 min).")
    parser.add_argument("--uninstall-watcher", action="store_true", help="Remove the gateway watcher.")
    parser.add_argument("--heal-gateway", action="store_true",
                        help=argparse.SUPPRESS)  # internal: invoked by the watcher, not for interactive use

    # Tray / menu-bar widget + lifecycle
    parser.add_argument("--tray", action="store_true", help="Run the Jarvis tray / menu-bar widget.")
    parser.add_argument("--install-tray", action="store_true", help="Autostart the tray widget at login and launch it now.")
    parser.add_argument("--uninstall-tray", action="store_true", help="Stop the tray widget and remove its autostart.")
    parser.add_argument("--uninstall", action="store_true",
                        help="Remove Jarvis Guardian entirely (hooks, tray, watcher, binary, config).")

    # Hook installation (global, for all projects)
    parser.add_argument("--guard", nargs="?", const="all", metavar="TARGET",
                        help="Install IDE hooks globally. TARGET: claude | cursor | codex | all (default).")
    parser.add_argument("--unguard", nargs="?", const="all", metavar="TARGET",
                        help="Remove IDE hooks. Same targets as --guard.")

    # Diagnostics
    parser.add_argument("--last-block", action="store_true", help="Show the most recent block event.")
    parser.add_argument("--logs", action="store_true", help="Show recent local audit log entries.")
    parser.add_argument("--logs-n", metavar="N", type=int, default=50, help="Number of log entries (default 50).")
    parser.add_argument("--logs-ide", metavar="IDE", default="", help="Filter --logs by IDE: cursor|claude|codex.")
    parser.add_argument("--logs-type", metavar="TYPE", default="", help="Filter --logs by type: block|skip|llm|file.")

    # parse_known_args (not parse_args): stale hooks installed by older versions
    # may still pass flags this build no longer defines (e.g. --cursor_gate_config,
    # --optimizer_system_path). Ignore them instead of hard-failing with exit 2 —
    # a hook that errors out would break the IDE turn.
    args, _unknown = parser.parse_known_args()

    if args.version:
        sys.stdout.write(f"jarvis-guardian {__version__}\n")
        sys.stdout.flush()
        os._exit(0)

    if args.configure:
        from jarvis_guardian.cli._server import cmd_configure
        sys.exit(cmd_configure(args.server_url or "", args.username or "", args.password or ""))

    if args.set_server is not None:
        from jarvis_guardian.cli._server import cmd_set_server
        sys.exit(cmd_set_server(args.set_server))

    if args.login:
        from jarvis_guardian.cli._server import cmd_login
        sys.exit(cmd_login(args.server_url or ""))

    if args.tray:
        from jarvis_guardian.cli._tray import run_tray
        sys.exit(run_tray())

    if args.install_tray:
        from jarvis_guardian.cli._tray import cmd_install_tray
        sys.exit(cmd_install_tray())

    if args.uninstall_tray:
        from jarvis_guardian.cli._tray import cmd_uninstall_tray
        sys.exit(cmd_uninstall_tray())

    if args.uninstall:
        from jarvis_guardian.cli._server import cmd_uninstall
        sys.exit(cmd_uninstall())

    if args.configure_timeout is not None:
        from jarvis_guardian.cli._server import cmd_configure_timeout
        sys.exit(cmd_configure_timeout(args.configure_timeout, args.dialog_timeout))

    if args.status:
        from jarvis_guardian.cli._server import cmd_status
        sys.exit(cmd_status())

    # argparse gives "" for a bare --security-scan and None when it is absent,
    # so test against None: "" means "scan the current directory".
    if args.security_scan is not None:
        from jarvis_guardian.cli._secscan import run as cmd_security_scan
        sys.exit(cmd_security_scan(args.security_scan, quiet=args.quiet))

    if args.enable_gateway:
        from jarvis_guardian.cli._server import cmd_enable_gateway
        sys.exit(cmd_enable_gateway())

    if args.disable_gateway:
        from jarvis_guardian.cli._server import cmd_disable_gateway
        sys.exit(cmd_disable_gateway())

    if args.install_watcher:
        from jarvis_guardian.cli._server import cmd_install_watcher
        sys.exit(cmd_install_watcher())

    if args.uninstall_watcher:
        from jarvis_guardian.cli._server import cmd_uninstall_watcher
        sys.exit(cmd_uninstall_watcher())

    if args.heal_gateway:
        from jarvis_guardian.cli._server import cmd_heal_gateway
        sys.exit(cmd_heal_gateway())

    if args.last_block:
        from jarvis_guardian.cli._audit import _last_block_path, read_last_block
        b = read_last_block()
        if not b:
            print(f"No block recorded yet. Log: {_last_block_path()}")
        else:
            print(f"Last block ({b.get('ts','?')}):")
            print(f"  IDE   : {b.get('source','?')} / {b.get('hook','?')}")
            print(f"  Reason: {b.get('reason','?')}")
            if b.get("detail"):
                print(f"  Detail: {b['detail'][:200]}")
        sys.exit(0)

    if args.logs:
        from jarvis_guardian.cli._audit import cmd_show_logs
        sys.exit(cmd_show_logs(n=args.logs_n, ide=args.logs_ide, log_type=args.logs_type))

    if args.guard is not None:
        from jarvis_guardian.cli import guard as _guard_mod
        sys.exit(_guard_mod.cmd_guard(args.guard))

    if args.unguard is not None:
        from jarvis_guardian.cli import guard as _guard_mod
        sys.exit(_guard_mod.cmd_unguard(args.unguard))

    # Hook dispatch
    if args.cursor_hook is not None:
        from jarvis_guardian.cli import cursor_hook
        cursor_hook.main(args.cursor_hook)
        return
    if args.claude_hook is not None:
        from jarvis_guardian.cli import claude_hook
        claude_hook.main(args.claude_hook)
        return
    if args.codex_hook is not None:
        from jarvis_guardian.cli import codex_hook
        codex_hook.main(args.codex_hook)
        return

    parser.print_help()
    sys.exit(1)


if __name__ == "__main__":
    main()
