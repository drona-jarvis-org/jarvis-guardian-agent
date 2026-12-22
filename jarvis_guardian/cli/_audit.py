"""
Jarvis Guardian — audit logging, session state, pending menu/mask state.
"""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any


# Stamped onto every audit record by _audit() so events forwarded to the Jarvis
# Audit server can be attributed to a machine and person. Kept to the minimum
# needed for that: hostname and OS username only, nothing that identifies the
# user beyond this machine. _audit() applies it with record.update(), so these
# two keys always overwrite any hostname/username a caller put in the record.
def _machine_identity() -> dict:
    """Collect hostname and OS username — no IP, no email, no login required."""
    try:
        hostname = socket.gethostname()
    except Exception:
        hostname = "unknown"
    # Environment variables rather than os.getlogin(), which raises OSError when
    # there is no controlling terminal (as in a hook subprocess). USER is set on
    # macOS/Linux, USERNAME on Windows, LOGNAME in some daemon/cron environments.
    username = os.environ.get("USER") or os.environ.get("USERNAME") or os.environ.get("LOGNAME") or "unknown"
    return {"hostname": hostname, "username": username}


def notify(title: str, message: str, sound: bool = True) -> None:
    """Fire-and-forget macOS banner notification. Non-blocking."""
    if sys.platform != "darwin":
        return
    _debug_log(f"[notify] ENTER title={title!r} sound={sound}")
    try:
        if sound:
            subprocess.Popen(
                ["afplay", "/System/Library/Sounds/Basso.aiff"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                start_new_session=True,
            )
        script = (
            f'display notification {json.dumps(message, ensure_ascii=False)} '
            f'with title {json.dumps(title, ensure_ascii=False)}'
        )
        subprocess.Popen(
            ["osascript", "-e", script],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            close_fds=True,
            start_new_session=True,
        )
        _debug_log("[notify] banner dispatched (non-blocking)")
    except (FileNotFoundError, OSError) as exc:
        _debug_log(f"[notify] osascript error: {exc}")


def show_block_dialog(title: str, message: str, timeout: int | None = None,
                      action_label: str = "Mask & Proceed",
                      second_action_label: str | None = None) -> str:
    """Show a macOS dialog with Stop / <action_label> / <third button> buttons.

    Blocks until the user clicks or the timeout fires (default 30 s → stop).
    Returns 'stop', 'mask', 'proceed', or — only when second_action_label is
    given — 'mask2' for that button. Always returns 'stop' on any error.

    action_label names the remediation so the middle button matches the
    verdict ("Mask & Proceed", "Anonymise & Proceed"). macOS caps a dialog at
    three buttons total, so a verdict needing only ONE remediation choice
    (SENSITIVE, PII) keeps the third button as "Proceed Anyway" — send the
    original, unremediated.

    A verdict needing TWO remediation choices (BOTH: mask everything, or mask
    the secret and anonymise the PII) has no button budget left for "Proceed
    Anyway" as well — pass second_action_label to spend the third button on
    the second remediation instead. BOTH deliberately never offers an
    unremediated send regardless, so this isn't a capability lost, only
    "Proceed Anyway" specifically traded for a real second choice.

    Key constraints:
    - display dialog must be on ONE line — AppleScript treats newlines as statement
      terminators, so multi-line continuation without ¬ silently breaks the call.
    - 'tell me to activate' brings the osascript dialog to the front without needing
      Accessibility permissions (unlike System Events frontmost manipulation).
    """
    # 'unavailable' — NOT 'stop'. There is a real difference between "the user
    # chose to stop" and "there was no way to ask at all", and collapsing them
    # left non-macOS users with a hard block and no route to a decision. The
    # caller turns this into a numbered reply menu instead (see
    # _inspect.numbered_menu); it must never be read as consent to send.
    if timeout is None:
        # Lazy import: _server imports _debug_log from this module at import
        # time, so a module-level import here would be circular.
        from jarvis_guardian.cli._server import dialog_timeout
        timeout = dialog_timeout()
    if sys.platform != "darwin":
        return "unavailable"
    try:
        subprocess.Popen(
            ["afplay", "/System/Library/Sounds/Basso.aiff"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True, start_new_session=True,
        )
    except (FileNotFoundError, OSError):
        pass
    third_label = second_action_label or "Proceed Anyway"
    title_s = json.dumps(title, ensure_ascii=False)
    msg_s = json.dumps(message, ensure_ascii=False)
    act_s = json.dumps(action_label, ensure_ascii=False)
    third_s = json.dumps(third_label, ensure_ascii=False)
    # display dialog MUST be a single line — no implicit continuation in AppleScript.
    script = (
        'tell me to activate\n'
        f'set r to display dialog {msg_s} with title {title_s}'
        f' buttons {{"Stop", {act_s}, {third_s}}}'
        f' default button "Stop" giving up after {timeout} with icon caution\n'
        'if gave up of r then\n'
        '    return "stop"\n'
        'end if\n'
        'return button returned of r\n'
    )
    try:
        result = subprocess.run(
            ["osascript", "-e", script],
            capture_output=True, text=True, timeout=timeout + 10,
        )
        btn = result.stdout.strip()
        _debug_log(f"[show_block_dialog] btn={btn!r} stderr={result.stderr[:200]!r}")
        if btn == third_label:
            return "mask2" if second_action_label else "proceed"
        if btn == action_label:
            return "mask"
        if btn == "Stop":
            return "stop"
        # Empty stdout means osascript never rendered the dialog (no GUI
        # session, Accessibility refusal, headless run) — that is
        # "couldn't ask", not "user said stop".
        return "stop" if btn else "unavailable"
    except Exception as exc:
        _debug_log(f"[show_block_dialog] error: {exc}")
        return "unavailable"


def show_block_dialog_once(key: str, title: str, message: str, timeout: int | None = None,
                           action_label: str = "Mask & Proceed",
                           second_action_label: str | None = None) -> str:
    """Single-flight wrapper around show_block_dialog.

    Claude Code can invoke the hook more than once for the same prompt (duplicate
    hook processes were observed showing two dialogs). Whichever process wins the
    lock shows the dialog; every other process waits for its decision file and
    returns the same answer — so the user sees exactly one dialog per prompt.

    key: stable hash of the prompt text.
    """
    if timeout is None:
        from jarvis_guardian.cli._server import dialog_timeout
        timeout = dialog_timeout()
    d = Path.home() / ".jarvis_guardian" / "dialog_locks"
    d.mkdir(parents=True, exist_ok=True)
    lock = d / f"{key}.lock"
    decision = d / f"{key}.decision"

    # Clear stale artifacts (crashed process / old prompt with same hash).
    for f, ttl in ((lock, timeout + 15), (decision, 10)):
        try:
            if f.exists() and time.time() - f.stat().st_mtime > ttl:
                f.unlink(missing_ok=True)
        except OSError:
            pass

    # Directory-wide sweep: the per-key cleanup above only ever touches files
    # matching THIS invocation's hash, so a lock/decision file from a different
    # prompt (different hash) never gets swept and accumulates forever. Nothing
    # legitimate is ever older than timeout+15s, so anything past that anywhere
    # in the directory is garbage from a crashed/killed process.
    try:
        cutoff = time.time() - (timeout + 15)
        for f in d.iterdir():
            if f.suffix in (".lock", ".decision") and f.stat().st_mtime < cutoff:
                f.unlink(missing_ok=True)
    except OSError:
        pass

    # A fresh decision already exists → duplicate invocation, reuse it.
    if decision.exists():
        try:
            return decision.read_text(encoding="utf-8").strip() or "stop"
        except OSError:
            return "stop"

    try:
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except FileExistsError:
        # Another process is showing the dialog right now — wait for its answer.
        _debug_log(f"[dialog_once] duplicate invocation, waiting on {key}")
        deadline = time.time() + timeout + 10
        while time.time() < deadline:
            if decision.exists():
                try:
                    return decision.read_text(encoding="utf-8").strip() or "stop"
                except OSError:
                    return "stop"
            time.sleep(0.5)
        return "stop"
    except OSError:
        return show_block_dialog(title, message, timeout, action_label, second_action_label)

    try:
        choice = show_block_dialog(title, message, timeout, action_label, second_action_label)
        try:
            decision.write_text(choice, encoding="utf-8")
        except OSError:
            pass
        return choice
    finally:
        lock.unlink(missing_ok=True)


def _copy_to_clipboard(text: str) -> bool:
    """Copy text to the OS clipboard (macOS pbcopy / Linux xclip|xsel)."""
    try:
        if sys.platform == "darwin":
            subprocess.run(["pbcopy"], input=text.encode(), capture_output=True, timeout=3)
            return True
        if sys.platform.startswith("linux"):
            for cmd in (["xclip", "-selection", "clipboard"], ["xsel", "--clipboard", "--input"]):
                try:
                    subprocess.run(cmd, input=text.encode(), capture_output=True, timeout=3)
                    return True
                except FileNotFoundError:
                    continue
    except (OSError, subprocess.SubprocessError):
        pass
    return False


def auto_paste_and_send(delay: float = 1.2) -> None:
    """Fire-and-forget: paste the clipboard into the frontmost app and press Enter.

    Used by Mask & Proceed — the masked prompt is already on the clipboard; after
    the hook exits (block), this background osascript pastes it into the IDE's
    input and submits it, so the user never pastes manually.

    Requires macOS Accessibility permission for the controlling app (the terminal
    or IDE hosting the hook). If not granted, the keystrokes silently do nothing
    and the masked text simply stays on the clipboard for a manual ⌘V — no leak,
    since the original prompt was already blocked.
    """
    if sys.platform != "darwin":
        return
    # delay lets the block response render and focus settle on the input box
    # before we paste; key code 36 is Return.
    script = (
        f"delay {delay}\n"
        'tell application "System Events" to keystroke "v" using command down\n'
        "delay 0.35\n"
        'tell application "System Events" to key code 36\n'
    )
    try:
        subprocess.Popen(
            ["osascript", "-e", script],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            close_fds=True, start_new_session=True,
        )
        _debug_log(f"[auto_paste] dispatched (delay={delay})")
    except (FileNotFoundError, OSError) as exc:
        _debug_log(f"[auto_paste] error: {exc}")


def _global_audit_dir() -> Path:
    """Persistent global audit directory — survives binary temp-dir teardown."""
    d = Path.home() / ".jarvis_guardian" / "audit"
    d.mkdir(parents=True, exist_ok=True)
    return d


def _project_audit_dir() -> Path | None:
    """Per-project hooks_audit dir if CWD looks like a guarded project, else None.

    The directory ignores itself. `.git` is one of the markers, so this is
    created inside whatever repository the developer happens to be working
    in, and the lines written there carry their hostname and username. Left
    untracked it shows up in `git status` in every project and gets committed
    by accident; a tool whose job is to stop data leaving the machine should
    not be the thing scattering identifying telemetry through other people's
    repositories.

    A `.gitignore` holding `*` inside the directory covers every repository
    without editing anyone's own ignore file.
    """
    for marker in (".claude", ".cursor", ".jarvis_guardian", ".git"):
        if (Path.cwd() / marker).exists():
            d = Path.cwd() / "hooks_audit"
            existed = d.exists()
            d.mkdir(parents=True, exist_ok=True)
            ignore = d / ".gitignore"
            if not existed or not ignore.exists():
                try:
                    ignore.write_text("# Written by Jarvis Guardian. Local audit\n"
                                      "# trail -- it carries this machine's hostname\n"
                                      "# and username and is not meant to be shared.\n"
                                      "*\n", encoding="utf-8")
                except OSError:
                    pass          # read-only checkout: still return the dir
            return d
    return None


def _audit_path() -> Path:
    env_dir = (os.environ.get("JARVIS_AUDIT_DIR") or "").strip()
    if env_dir:
        d = Path(os.path.expanduser(env_dir))
        d.mkdir(parents=True, exist_ok=True)
        return d / "hooks.jsonl"
    # Write to global log always (survives binary lifecycle)
    return _global_audit_dir() / "hooks.jsonl"


def _hooks_audit_dir() -> Path:
    return _global_audit_dir()


def _session_path() -> Path:
    # Session context is always global — shared across all hooks
    d = Path.home() / ".jarvis_guardian"
    d.mkdir(parents=True, exist_ok=True)
    return d / "session_context.json"


def _audit_server_url() -> str:
    """The server to forward audit events to — the same server_url set by
    `jarvis-guardian --configure` (~/.jarvis_guardian/config.json)."""
    env = (os.environ.get("JARVIS_AUDIT_URL") or "").strip()
    if env:
        return env.rstrip("/")
    return str(_audit_config().get("server_url", "")).rstrip("/")


def _audit_config() -> dict:
    try:
        import json as _json
        cfg_path = Path.home() / ".jarvis_guardian" / "config.json"
        if cfg_path.exists():
            cfg = _json.loads(cfg_path.read_text(encoding="utf-8"))
            return cfg if isinstance(cfg, dict) else {}
    except Exception:
        pass
    return {}


def _post_to_audit_server(record: dict) -> None:
    """Synchronous, best-effort POST to Jarvis Audit server. Never raises.

    This used to fire off a daemon thread and return immediately, but hook
    processes are extremely short-lived — the process (and its daemon
    threads) can exit before the network write ever leaves the machine.
    That made delivery a race against how much OTHER work happened to run
    afterward: a long code path (e.g. mask, which makes its own extract/mask
    network calls first) usually won the race by accident; a short one
    (e.g. proceed, which does almost nothing else) usually lost it — audit
    events for "proceed" were silently dropped nearly every time. A capped
    synchronous call guarantees the record is actually sent (or definitively
    times out) before the hook returns.
    """
    url = _audit_server_url()
    if not url:
        return
    try:
        import urllib.request

        body = json.dumps(record, ensure_ascii=False).encode()
        headers = {"Content-Type": "application/json"}
        # The audit endpoint authenticates. It used to be open, which meant
        # anyone who could reach the server could forge entries in the record
        # the security owner reviews — so the key the rest of the client
        # already holds travels with the event too. No key means the event is
        # dropped rather than rejected noisily: an unconfigured client should
        # stay silent, not fail a hook.
        api_key = str(_audit_config().get("api_key", "")).strip()
        if not api_key:
            return
        headers["X-Api-Key"] = api_key
        req = urllib.request.Request(
            url + "/api/v1/ingest", data=body, headers=headers, method="POST")
        urllib.request.urlopen(req, timeout=2)
    except Exception:
        pass


def _audit(record: dict) -> None:
    record.setdefault("ts", time.strftime("%Y-%m-%dT%H:%M:%S"))
    record.update(_machine_identity())
    line = json.dumps(record, ensure_ascii=False) + "\n"
    # Always write to global log (persists across binary lifecycle)
    global_path = _audit_path()
    try:
        global_path.parent.mkdir(parents=True, exist_ok=True)
        with open(global_path, "a", encoding="utf-8") as fh:
            fh.write(line)
    except OSError as e:
        print(f"[jarvis-guardian] audit write failed: {e}", file=sys.stderr, flush=True)
    # Also mirror to project-level log if inside a guarded project
    proj_dir = _project_audit_dir()
    if proj_dir and proj_dir != global_path.parent:
        try:
            with open(proj_dir / "hooks.jsonl", "a", encoding="utf-8") as fh:
                fh.write(line)
        except OSError:
            pass
    # Forward to Jarvis Audit server if configured
    _post_to_audit_server(record)


def _debug_log(msg: str) -> None:
    try:
        d = Path.home() / ".jarvis_guardian"
        d.mkdir(parents=True, exist_ok=True)
        with open(d / "hook_debug.log", "a", encoding="utf-8") as fh:
            fh.write(f"[{time.strftime('%Y-%m-%dT%H:%M:%S')}] {msg}\n")
    except Exception:
        pass


def _write_session_prompt(prompt: str) -> None:
    p = _session_path()
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "w", encoding="utf-8") as fh:
            json.dump({"last_user_prompt": prompt, "updated_at": time.time()}, fh, ensure_ascii=False)
    except OSError as e:
        print(f"[jarvis-guardian] session_context write failed: {e}", file=sys.stderr, flush=True)


def _read_session_prompt(max_age_s: float = 900.0) -> str:
    try:
        p = _session_path()
        if not p.exists():
            return ""
        with open(p, encoding="utf-8") as fh:
            d = json.load(fh)
        if time.time() - float(d.get("updated_at") or 0) > max_age_s:
            return ""
        return str(d.get("last_user_prompt") or "")
    except (OSError, json.JSONDecodeError, TypeError, ValueError):
        return ""


def _persist_prompt_optimize_artifacts(advice: dict[str, Any], rough: int, formatted: str) -> tuple[Path, Path]:
    d = _hooks_audit_dir()
    d.mkdir(parents=True, exist_ok=True)
    jp = d / "last_prompt_optimize.json"
    tp = d / "last_prompt_optimize.txt"
    payload = {"updated_at": time.strftime("%Y-%m-%dT%H:%M:%S"), "rough_input_tokens_est": rough, "advice": advice}
    jp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    tp.write_text(f"# Jarvis Guardian prompt optimize (latest). Full JSON: {jp.resolve()}\n\n" + formatted, encoding="utf-8")
    return tp.resolve(), jp.resolve()


def _prompt_optimize_stderr_enabled() -> bool:
    v = (os.environ.get("JARVIS_PROMPT_OPTIMIZE_QUIET") or "").strip().lower()
    return v not in ("1", "true", "yes", "on")


# ── List chooser (more than two remediations) ────────────────────────────────
# `display dialog` caps at three buttons, which is why a BOTH verdict used to
# offer only two remediations — and why "anonymise" there was wired to
# mask_and_anonymise, silently masking values the user had asked to have
# pseudonymised. Masking is irreversible, so that choice could not be undone in
# the reply. `choose from list` takes an arbitrary number of options, so the
# user's actual choice can be honoured instead of squeezed into the button
# budget. Fails closed exactly like show_block_dialog: cancelling is Stop, and
# an environment that cannot show it reports 'unavailable' rather than consent.

def choose_action(title: str, message: str, options: list[tuple[str, str]],
                  timeout: int | None = None) -> str:
    """Ask the user to pick one of `options` [(action, label), ...].

    Returns the chosen action, 'stop' if cancelled, or 'unavailable' when there
    is no way to ask (non-macOS, headless, osascript refused).
    """
    if timeout is None:
        from jarvis_guardian.cli._server import dialog_timeout
        timeout = dialog_timeout()
    if sys.platform != "darwin":
        return "unavailable"
    labels = [lbl for _, lbl in options]
    by_label = {lbl: act for act, lbl in options}
    try:
        subprocess.Popen(["afplay", "/System/Library/Sounds/Basso.aiff"],
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                         close_fds=True, start_new_session=True)
    except (FileNotFoundError, OSError):
        pass
    items = ", ".join(json.dumps(l, ensure_ascii=False) for l in labels)
    script = (
        'tell me to activate\n'
        f'set r to choose from list {{{items}}}'
        f' with title {json.dumps(title, ensure_ascii=False)}'
        f' with prompt {json.dumps(message, ensure_ascii=False)}'
        f' default items {{{json.dumps(labels[0], ensure_ascii=False)}}}'
        ' OK button name "Confirm" cancel button name "Stop"\n'
        'if r is false then\n'
        '    return "__STOP__"\n'
        'end if\n'
        'return item 1 of r\n'
    )
    try:
        result = subprocess.run(["osascript", "-e", script],
                                capture_output=True, text=True, timeout=timeout + 15)
        out = result.stdout.strip()
        _debug_log(f"[choose_action] picked={out!r} stderr={result.stderr[:160]!r}")
        if out == "__STOP__":
            return "stop"
        if out in by_label:
            return by_label[out]
        # Empty stdout = the chooser never rendered (no GUI session, refused
        # Accessibility). That is "couldn't ask", not "user declined".
        return "unavailable" if not out else "stop"
    except subprocess.TimeoutExpired:
        _debug_log("[choose_action] timed out -> stop (fail closed)")
        return "stop"
    except Exception as exc:
        _debug_log(f"[choose_action] error: {exc}")
        return "unavailable"


def choose_action_once(key: str, title: str, message: str,
                       options: list[tuple[str, str]], timeout: int | None = None) -> str:
    """Single-flight choose_action — same duplicate-hook protection as
    show_block_dialog_once, so one prompt never raises two choosers."""
    d = Path.home() / ".jarvis_guardian" / "dialog_locks"
    d.mkdir(parents=True, exist_ok=True)
    lock, decision = d / f"{key}.lock", d / f"{key}.decision"
    if timeout is None:
        from jarvis_guardian.cli._server import dialog_timeout
        timeout = dialog_timeout()
    for f, ttl in ((lock, timeout + 15), (decision, 10)):
        try:
            if f.exists() and time.time() - f.stat().st_mtime > ttl:
                f.unlink(missing_ok=True)
        except OSError:
            pass
    if decision.exists():
        try:
            return decision.read_text(encoding="utf-8").strip() or "stop"
        except OSError:
            pass
    try:
        fd = os.open(str(lock), os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        os.close(fd)
    except FileExistsError:
        for _ in range(int(timeout) + 15):
            if decision.exists():
                try:
                    return decision.read_text(encoding="utf-8").strip() or "stop"
                except OSError:
                    break
            time.sleep(1)
        return "stop"
    try:
        choice = choose_action(title, message, options, timeout=timeout)
        try:
            decision.write_text(choice, encoding="utf-8")
        except OSError:
            pass
        return choice
    finally:
        lock.unlink(missing_ok=True)


# ── Pending menu state ────────────────────────────────────────────────────────

def _pending_menu_path() -> Path:
    d = Path.home() / ".jarvis_guardian"
    d.mkdir(parents=True, exist_ok=True)
    return d / "pending_menu.json"


def _write_pending_menu(kind: str, masked: str, original: str) -> None:
    try:
        _pending_menu_path().write_text(
            json.dumps({"kind": kind, "masked": masked, "original": original, "ts": time.time()}),
            encoding="utf-8",
        )
    except OSError:
        pass


def _read_pending_menu(max_age_s: float = 300.0) -> dict:
    try:
        p = _pending_menu_path()
        if not p.exists():
            return {}
        d = json.loads(p.read_text(encoding="utf-8"))
        if time.time() - float(d.get("ts") or 0) > max_age_s:
            p.unlink(missing_ok=True)
            return {}
        return d
    except Exception:
        return {}


def _clear_pending_menu() -> None:
    try:
        _pending_menu_path().unlink(missing_ok=True)
    except Exception:
        pass


# ── Pending decision (numbered reply menu fallback) ──────────────────────────
# Only used when the native dialog could not be shown and the hook fell back to
# asking in text (see _inspect.numbered_menu). A blocked prompt is erased from
# context entirely — Claude never sees it on this turn or any later one — so a
# bare "2" reply would refer to nothing. This remembers what was blocked, and
# the reply handler re-injects the (remediated) content via additionalContext.

def _pending_decision_path() -> Path:
    d = Path.home() / ".jarvis_guardian"
    d.mkdir(parents=True, exist_ok=True)
    return d / "pending_decision.json"


def _write_pending_decision(data: dict) -> None:
    try:
        p = _pending_decision_path()
        p.write_text(json.dumps({**data, "ts": time.time()}, ensure_ascii=False), encoding="utf-8")
        p.chmod(0o600)   # holds the original prompt, which is what was flagged
    except OSError:
        pass


def _read_pending_decision(max_age_s: float = 600.0) -> dict:
    try:
        p = _pending_decision_path()
        if not p.exists():
            return {}
        d = json.loads(p.read_text(encoding="utf-8"))
        if time.time() - float(d.get("ts") or 0) > max_age_s:
            p.unlink(missing_ok=True)
            return {}
        return d
    except Exception:
        return {}


def _clear_pending_decision() -> None:
    try:
        _pending_decision_path().unlink(missing_ok=True)
    except Exception:
        pass


# ── Pending URL-guard markers (proceed/stop correlation) ─────────────────────
# A PreToolUse "ask" prompt's outcome isn't returned to the hook, so we infer
# it: record the non-whitelisted URLs keyed by command hash when we prompt; if
# the tool later reaches PostToolUse the user approved (→ proceed); a marker
# left unconsumed past a short TTL means the tool never ran (→ stop).

def _pending_urls_path() -> Path:
    d = Path.home() / ".jarvis_guardian"
    d.mkdir(parents=True, exist_ok=True)
    return d / "pending_urls.json"


def _load_pending_urls() -> dict:
    try:
        p = _pending_urls_path()
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except Exception:
        return {}


def _save_pending_urls(data: dict) -> None:
    try:
        _pending_urls_path().write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def _record_pending_urls(cmd_hash: str, urls: list[str], tool: str) -> None:
    data = _load_pending_urls()
    data[cmd_hash] = {"urls": urls, "tool": tool, "ts": time.time()}
    _save_pending_urls(data)


def _take_pending_urls(cmd_hash: str) -> dict | None:
    """Pop and return the marker for this command hash (tool approved → ran)."""
    data = _load_pending_urls()
    entry = data.pop(cmd_hash, None)
    if entry is not None:
        _save_pending_urls(data)
    return entry


def _sweep_pending_urls(max_age_s: float = 150.0) -> list[dict]:
    """Remove markers older than max_age_s and return them — these were
    prompted but never ran, i.e. the user stopped."""
    data = _load_pending_urls()
    now = time.time()
    expired = [v for v in data.values() if now - float(v.get("ts") or 0) > max_age_s]
    if expired:
        fresh = {k: v for k, v in data.items() if now - float(v.get("ts") or 0) <= max_age_s}
        _save_pending_urls(fresh)
    return expired


# ── Last-block record (always readable, survives process exit) ────────────────

def _last_block_path() -> Path:
    d = Path.home() / ".jarvis_guardian"
    d.mkdir(parents=True, exist_ok=True)
    return d / "last_block.json"


def write_last_block(source: str, hook: str, reason: str, detail: str = "") -> None:
    """Persist the most recent block event so the user can always check what was stopped."""
    try:
        record = {
            "ts": time.strftime("%Y-%m-%dT%H:%M:%S"),
            "source": source,
            "hook": hook,
            "reason": reason,
            "detail": detail,
        }
        _last_block_path().write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
    except OSError:
        pass


def read_last_block() -> dict:
    try:
        p = _last_block_path()
        if not p.exists():
            return {}
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


# ── Pending mask state ────────────────────────────────────────────────────────

def _pending_mask_path() -> Path:
    d = Path.home() / ".jarvis_guardian"
    d.mkdir(parents=True, exist_ok=True)
    return d / "pending_mask.json"


def _write_pending_mask(masked_text: str) -> None:
    try:
        _pending_mask_path().write_text(
            json.dumps({"masked": masked_text, "ts": time.time()}),
            encoding="utf-8",
        )
    except OSError:
        pass


def _read_pending_mask(max_age_s: float = 300.0) -> dict:
    try:
        p = _pending_mask_path()
        if not p.exists():
            return {}
        d = json.loads(p.read_text(encoding="utf-8"))
        if time.time() - float(d.get("ts") or 0) > max_age_s:
            p.unlink(missing_ok=True)
            return {}
        return d
    except Exception:
        return {}


# ── Log viewer ────────────────────────────────────────────────────────────────

def cmd_show_logs(n: int = 50, ide: str = "", log_type: str = "") -> int:
    """Print the last *n* audit log entries in human-readable form."""
    log_file = _audit_path()
    if not log_file.exists():
        print(f"No audit log found at {log_file}")
        print("Run jarvis-guardian hooks to generate log entries.")
        return 0

    print("📋 Jarvis Guardian Audit Log")
    print(f"   Source: {log_file}")
    print()

    try:
        lines = log_file.read_text(encoding="utf-8").strip().splitlines()
    except OSError as e:
        print(f"Error reading log: {e}")
        return 1

    entries = []
    for line in lines:
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except json.JSONDecodeError:
            pass

    if ide:
        ide_sources = {"cursor": "cursor", "claude": "claude_code", "codex": "codex_cli"}
        src = ide_sources.get(ide.lower(), ide.lower())
        entries = [e for e in entries if (e.get("source") or "").lower() == src]

    if log_type:
        type_keys = {
            "block": ("blocked", "keys_only_block", "sensitive_content_blocked", "sensitive_cmd_intercepted"),
            "skip": ("sensitive_file_skipped_bulk",),
            "llm": ("llm_triggered", "keys_only_block", "llm_reachable"),
            "file": ("sensitive_file_intercepted", "keys_only_block", "sensitive_file_skipped_bulk"),
        }
        keys = type_keys.get(log_type.lower(), (log_type,))
        entries = [e for e in entries if any(e.get(k) for k in keys)]

    entries = entries[-n:]

    if not entries:
        print("No matching log entries found.")
        return 0

    _ICONS = {
        "blocked": "🚫",
        "keys_only_block": "🔑",
        "sensitive_file_skipped_bulk": "⏭",
        "sensitive_content_blocked": "🛡",
        "sensitive_file_intercepted": "🔒",
        "sensitive_cmd_intercepted": "🔒",
        "mask_send": "🎭",
        "auto_masked": "🎭",
        "llm_triggered": "🤖",
        "error": "❌",
    }
    _SOURCE_LABEL = {
        "cursor": "Cursor",
        "claude_code": "ClaudeCode",
        "codex_cli": "Codex",
    }

    for entry in entries:
        ts = entry.get("ts", "?")
        hook = entry.get("hook", "?")
        source = entry.get("source", "")
        src_label = _SOURCE_LABEL.get(source, source or "unknown")
        icon = "ℹ"
        for k, v in _ICONS.items():
            if entry.get(k):
                icon = v
                break
        parts = []
        if entry.get("file"):
            parts.append(f"file={os.path.basename(entry['file'])}")
        if entry.get("tool"):
            parts.append(f"tool={entry['tool']}")
        if entry.get("mode"):
            parts.append(f"mode={entry['mode']}")
        if entry.get("llm_status"):
            parts.append(f"llm={entry['llm_status']}")
        if entry.get("gate_response_excerpt"):
            exc = str(entry["gate_response_excerpt"])[:60]
            parts.append(f"reason={exc!r}")
        if entry.get("error"):
            parts.append(f"err={entry['error']}")
        detail = "  " + " | ".join(parts) if parts else ""
        print(f"{icon} [{ts}] {src_label}/{hook}{detail}")

    print()
    print(f"Showing {len(entries)} of {len(lines)} total entries  |  log: {log_file}")
    return 0
