"""
Jarvis Guardian client — thin wrapper over the Jarvis Server API.

All decisions (block / mask / extract / check-file) are made by the server.
The client only holds a server URL + api_key (from `jarvis-guardian --configure`)
and forwards content.

Fail-open + warn: if the server is unreachable, every call returns a safe
"not sensitive" result AND a one-time desktop banner tells the user Guardian
is temporarily not protecting them.
"""
from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.request
from pathlib import Path

from jarvis_guardian.cli._audit import _debug_log


def _config_path() -> Path:
    d = Path.home() / ".jarvis_guardian"
    d.mkdir(parents=True, exist_ok=True)
    return d / "config.json"


def read_config() -> dict:
    p = _config_path()
    try:
        return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}
    except (OSError, json.JSONDecodeError):
        return {}


def write_config(cfg: dict) -> None:
    p = _config_path()
    p.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")
    try:
        p.chmod(0o600)  # holds the api_key
    except OSError:
        pass


def is_configured() -> bool:
    cfg = read_config()
    return bool(cfg.get("server_url") and cfg.get("api_key"))


# ── Timeout ladder ───────────────────────────────────────────────────────────
# Three nested waits, and they MUST stay ordered: the IDE's hook timeout has to
# outlast everything the hook does, or the IDE kills the hook mid-decision and
# continues WITHOUT it — the gate failing open exactly when it found something.
# That is not hypothetical: with the IDE default of 60s, a 43s scan plus a
# review dialog blew the budget and a correctly-detected `both` verdict was
# abandoned, sending the prompt unremediated.
#
#   request  each HTTP call to the Jarvis Server. Detection is an LLM round
#            trip; a cold call against a CPU-hosted model measured 195s.
#   dialog   how long you get to read the finding and choose. Timing out here
#            fails CLOSED (treated as Stop), so it is generous on purpose.
#   hook     what the IDE must allow: a worst-case turn is inspect + dialog +
#            apply, so this is derived from the other two and never set by hand.
#
# Tune with:  jarvis-guardian --configure-timeout <seconds>
_DEFAULT_REQUEST_TIMEOUT = 600.0    # 10 minutes
_DEFAULT_DIALOG_TIMEOUT = 300.0     # 5 minutes
_MIN_REQUEST_TIMEOUT = 30.0


def request_timeout() -> float:
    """Per-HTTP-call timeout, from config (default 600s)."""
    try:
        v = float(read_config().get("request_timeout") or _DEFAULT_REQUEST_TIMEOUT)
    except (TypeError, ValueError):
        return _DEFAULT_REQUEST_TIMEOUT
    return max(_MIN_REQUEST_TIMEOUT, v)


def dialog_timeout() -> int:
    """Seconds the review dialog waits for a human. Fails closed on expiry."""
    try:
        v = float(read_config().get("dialog_timeout") or _DEFAULT_DIALOG_TIMEOUT)
    except (TypeError, ValueError):
        v = _DEFAULT_DIALOG_TIMEOUT
    return int(max(15.0, v))


def hook_timeout() -> int:
    """What the IDE must allow for one hook run: the worst-case turn is
    inspect + the human deciding + apply, plus headroom for process start."""
    return int(request_timeout() * 2 + dialog_timeout() + 60)


# ── One-time "server unreachable" warning ────────────────────────────────────

_WARN_INTERVAL_S = 3600  # at most one banner per hour


def _warn_reauth_once() -> None:
    """api_key invalid/expired — throttled banner that points at browser login.
    The tray widget also surfaces this state and offers a one-click sign-in."""
    from jarvis_guardian.cli._audit import notify
    stamp = Path.home() / ".jarvis_guardian" / ".last_reauth_warn"
    try:
        last = float(stamp.read_text()) if stamp.exists() else 0.0
    except (OSError, ValueError):
        last = 0.0
    if time.time() - last < _WARN_INTERVAL_S:
        return
    try:
        stamp.write_text(str(time.time()))
    except OSError:
        pass
    notify("Jarvis Guardian — Sign in again",
           "Your key expired. Click the Jarvis tray icon to sign in, or run: jarvis-guardian --login",
           sound=False)


def _warn_unreachable_once() -> None:
    from jarvis_guardian.cli._audit import notify
    stamp = Path.home() / ".jarvis_guardian" / ".last_unreachable_warn"
    try:
        last = float(stamp.read_text()) if stamp.exists() else 0.0
    except (OSError, ValueError):
        last = 0.0
    if time.time() - last < _WARN_INTERVAL_S:
        return
    try:
        stamp.write_text(str(time.time()))
    except OSError:
        pass
    notify(
        "Jarvis Guardian — Server Unreachable",
        "Can't reach the Jarvis Server. Prompts are passing through UNPROTECTED until it's back.",
        sound=False,
    )


def _warn_gateway_inactive_once() -> None:
    """gateway_enabled is set in config, but THIS session isn't actually
    routed through it — Claude Code only reads ANTHROPIC_BASE_URL at process
    launch, so a window opened before --enable-gateway ran (or before a key
    rotation) keeps talking to api.anthropic.com directly no matter what
    settings.json now says. Anonymised values in the model's reply then never
    get restored, silently, until the IDE is restarted."""
    from jarvis_guardian.cli._audit import notify
    stamp = Path.home() / ".jarvis_guardian" / ".last_gateway_mismatch_warn"
    try:
        last = float(stamp.read_text()) if stamp.exists() else 0.0
    except (OSError, ValueError):
        last = 0.0
    if time.time() - last < _WARN_INTERVAL_S:
        return
    try:
        stamp.write_text(str(time.time()))
    except OSError:
        pass
    notify(
        "Jarvis Guardian — Restart Needed",
        "The masking gateway is enabled but this window started before it activated, "
        "so anonymised values won't be restored in replies yet. Restart your IDE to fix this.",
        sound=False,
    )


def _warn_gateway_off_once() -> None:
    """Anonymise was chosen, but the gateway is not enabled at all.

    De-anonymisation happens ONLY on the gateway's response path — no IDE hook
    sees a model reply's text in time to rewrite it. With the gateway off, the
    pseudonyms the model was given are the pseudonyms you read back, forever.
    That is a legitimate way to run (the real values simply never leave), but
    it was completely silent, which reads as "de-anonymisation is broken".
    """
    from jarvis_guardian.cli._audit import notify
    stamp = Path.home() / ".jarvis_guardian" / ".last_gateway_off_warn"
    try:
        last = float(stamp.read_text()) if stamp.exists() else 0.0
    except (OSError, ValueError):
        last = 0.0
    if time.time() - last < _WARN_INTERVAL_S:
        return
    try:
        stamp.write_text(str(time.time()))
    except OSError:
        pass
    notify(
        "Jarvis Guardian — Reply Will Keep Pseudonyms",
        "Content was anonymised, but the masking gateway is off, so the reply "
        "cannot be restored. Enable it: jarvis-guardian --enable-gateway",
        sound=False,
    )


def gateway_state() -> tuple[str, str]:
    """(state, what_to_do) — a precise diagnosis, not a guess.

    De-anonymisation happens ONLY on the gateway's response path, so "is the
    gateway actually carrying this window's traffic" is the question that
    matters. Three different situations used to produce the same vague
    "gateway is not active" message, each needing a different fix:

      active        this process is routed; restores will happen.
      stale_window  settings.json is CORRECT but this IDE window launched
                    before that value was written. ANTHROPIC_BASE_URL is read
                    once at process start, so the fix is a restart — and the
                    restart must be the LAST step. --enable-gateway is
                    idempotent and re-running it changes nothing here; it is
                    simply not what is missing.
      key_rotated   settings.json points at the gateway but embeds an OLD
                    api_key (a re-login issues a new one). Requests would
                    401. Needs --enable-gateway, THEN a restart.
      disabled      never enabled.
      unconfigured  no server/key yet.
    """
    cfg = read_config()
    if not cfg.get("server_url") or not cfg.get("api_key"):
        return ("unconfigured", "Run: jarvis-guardian --login")

    expected = gateway_url()
    live = (os.environ.get("ANTHROPIC_BASE_URL") or "").strip().rstrip("/")
    if expected and live == expected:
        return ("active", "")

    # What does the IDE's own settings file say? That is what the NEXT launch
    # will use, and it distinguishes "you must restart" from "you must enable".
    settings_url = ""
    try:
        settings_url = ((_load_claude_settings().get("env") or {})
                        .get("ANTHROPIC_BASE_URL") or "").strip().rstrip("/")
    except Exception:
        pass

    if settings_url == expected and expected:
        return ("stale_window",
                "settings.json is already correct — this IDE window just started before that "
                "value was written. Nothing left to configure: FULLY QUIT and reopen the IDE, "
                "and make the restart the LAST step. (Re-running --enable-gateway is harmless "
                "but changes nothing, because the value is already right.)")
    if settings_url and "/api/v1/gateway/claude/" in settings_url:
        return ("key_rotated",
                "settings.json points at the gateway but with an OLD api_key (a re-login "
                "issues a new one), so requests would fail auth. Run: "
                "jarvis-guardian --enable-gateway, then fully quit and reopen the IDE.")
    if cfg.get("gateway_enabled"):
        return ("stale_window",
                "Gateway is enabled but this window is not routed through it. "
                "Fully quit and reopen the IDE.")
    return ("disabled",
            "Run: jarvis-guardian --enable-gateway, then fully quit and reopen the IDE.")


def deanonymisation_will_happen() -> bool:
    """Will anonymised values be restored in the model's reply?

    True only when THIS session's traffic actually flows through the gateway.
    Anything else — gateway never enabled, or enabled after this IDE window
    launched (ANTHROPIC_BASE_URL is read once at process start) — means the
    reply keeps the pseudonyms. Warns (throttled) about whichever case applies,
    because both used to fail silently and look identical to a broken feature.
    """
    state, fix = gateway_state()
    if state == "active":
        return True
    from jarvis_guardian.cli._audit import notify
    stamp = Path.home() / ".jarvis_guardian" / f".last_gw_warn_{state}"
    try:
        last = float(stamp.read_text()) if stamp.exists() else 0.0
    except (OSError, ValueError):
        last = 0.0
    if time.time() - last >= _WARN_INTERVAL_S:
        try:
            stamp.write_text(str(time.time()))
        except OSError:
            pass
        title = {"stale_window": "Jarvis Guardian — Restart Your IDE",
                 "key_rotated":  "Jarvis Guardian — Gateway Key Is Stale",
                 "disabled":     "Jarvis Guardian — Reply Will Keep Pseudonyms",
                 "unconfigured": "Jarvis Guardian — Not Signed In"}.get(state, "Jarvis Guardian")
        notify(title, fix[:200], sound=False)
    _debug_log(f"[gateway] state={state} — {fix}")
    return False


def offer_to_enable_gateway(state: str) -> str:
    """The gateway is what restores pseudonyms. Offer to turn it on, here.

    Telling someone to go and run `jarvis-guardian --enable-gateway` is a
    worse answer than doing it, because the only part that genuinely needs
    a human is the restart: ANTHROPIC_BASE_URL is read once at process
    launch, so no amount of config written now reaches this window.

    It is still asked rather than done, and that is deliberate. Enabling the
    gateway routes ALL of this IDE's model traffic through the Jarvis
    server, and if that server is down the IDE's requests fail rather than
    quietly bypassing it. That is the right failure mode for a masking
    proxy, but it is not a change to make behind someone's back.

    Only `disabled` and `key_rotated` are worth asking about -- the other
    states need a restart and nothing else, so asking would be noise.

    Returns the state after the attempt: "enabled_restart_needed" when the
    config was written, otherwise the state it was handed.
    """
    if state not in ("disabled", "key_rotated"):
        return state
    from jarvis_guardian.cli._audit import show_block_dialog_once
    why = ("The masking gateway is off, so the pseudonyms in this reply will "
           "not be restored to the real values."
           if state == "disabled" else
           "The masking gateway is configured with an old key, so replies "
           "cannot be restored until it is refreshed.")
    answer = show_block_dialog_once(
        f"gateway-offer-{state}",
        "Jarvis Guardian — Restore Real Values In Replies?",
        f"{why}\n\nTurning it on routes this IDE's model traffic through "
        f"the Jarvis server, and takes effect after you restart the IDE.",
        action_label="Turn On Gateway",
        second_action_label="Not Now")
    # show_block_dialog returns 'mask' for the middle (action) button --
    # see its docstring. 'mask2' is the third button, here "Not Now".
    if answer != "mask":
        return state
    try:
        rc = cmd_enable_gateway()
    except Exception as exc:  # noqa: BLE001
        _debug_log(f"[gateway] enable from dialog failed: {exc!r}")
        return state
    return "enabled_restart_needed" if rc == 0 else state


def gateway_configured_but_inactive() -> bool:
    """Back-compat wrapper: True when restoration will NOT happen."""
    return not deanonymisation_will_happen()


# ── Low-level POST ───────────────────────────────────────────────────────────

def _post(path: str, payload: dict, timeout: float | None = None) -> dict | None:
    """POST to the server with the api_key. Returns parsed JSON, or None on any
    failure (network, auth, non-200) — callers fail open."""
    cfg = read_config()
    url, key = cfg.get("server_url", "").rstrip("/"), cfg.get("api_key", "")
    if not url or not key:
        _debug_log(f"[server] not configured — skipping {path}")
        return None
    if timeout is None:
        timeout = request_timeout()
    body = json.dumps(payload).encode()
    req = urllib.request.Request(
        f"{url}{path}", data=body,
        headers={"Content-Type": "application/json", "X-API-Key": key},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        _debug_log(f"[server] {path} HTTP {e.code}")
        if e.code == 401:
            _warn_reauth_once()
        return None
    except Exception as e:
        _debug_log(f"[server] {path} error: {e}")
        _warn_unreachable_once()
        return None


# ── Public API (mirrors the server's guardian router) ────────────────────────

def scan(content: str) -> dict:
    """Return {blocked: bool, reason: str, reachable: bool}. Fail-open."""
    r = _post("/api/v1/guardian/scan", {"content": content})
    if r is None:
        return {"blocked": False, "reason": "", "reachable": False}
    return {"blocked": bool(r.get("blocked")), "reason": r.get("reason", ""), "reachable": True}


def mask(content: str) -> dict:
    """Return {masked: str, reachable: bool}. Fail-open (returns original)."""
    r = _post("/api/v1/guardian/mask", {"content": content})
    if r is None:
        return {"masked": content, "reachable": False}
    return {"masked": r.get("masked", content), "reachable": True}


def extract(content: str, reason: str = "") -> dict:
    """Return {literals: [str], reachable: bool}."""
    r = _post("/api/v1/guardian/extract", {"content": content, "reason": reason})
    if r is None:
        return {"literals": [], "reachable": False}
    return {"literals": list(r.get("literals") or []), "reachable": True}


def check_file(file_path: str) -> dict:
    """Return {sensitive: bool, mode: str, reachable: bool}. Fail-open."""
    r = _post("/api/v1/guardian/check-file", {"file_path": file_path})
    if r is None:
        return {"sensitive": False, "mode": "block", "reachable": False}
    return {"sensitive": bool(r.get("sensitive")), "mode": r.get("mode", "block"), "reachable": True}


def register_mask(literals: list[str], reason: str = "") -> dict:
    """Record literals for the gateway to redact from this user's outgoing
    model requests. The server also logs this as an incident. Fail-closed:
    if the server can't be reached, `registered` is 0 and callers must NOT
    treat the secret as protected."""
    r = _post("/api/v1/guardian/mask-store", {"literals": literals, "reason": reason})
    if r is None:
        return {"registered": 0, "reachable": False}
    return {"registered": int(r.get("registered", 0)), "reachable": True}


# ── PII pipeline (batch endpoints — chunking/batching in _pii.py) ────────────

def _get(path: str, timeout: float | None = None) -> dict | None:
    """GET with the api_key. None on any failure — callers fail open."""
    cfg = read_config()
    url, key = cfg.get("server_url", "").rstrip("/"), cfg.get("api_key", "")
    if not url or not key:
        return None
    if timeout is None:
        timeout = request_timeout()
    req = urllib.request.Request(f"{url}{path}", headers={"X-API-Key": key}, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        _debug_log(f"[server] GET {path} error: {e}")
        return None


def pii_config() -> dict:
    """{enabled, chunk_chars, batch_size} — org-controlled, server-served.
    Unreachable server → enabled False (skip PII rather than guess limits)."""
    r = _get("/api/v1/pii/config")
    if r is None:
        return {"enabled": False, "chunk_chars": 4000, "batch_size": 10, "reachable": False}
    return {"enabled": bool(r.get("enabled")), "chunk_chars": int(r.get("chunk_chars", 4000)),
            "batch_size": int(r.get("batch_size", 10)), "reachable": True}


def pii_scan(chunks: list[str]) -> dict:
    """Per-chunk verdicts for ONE batch. Fail-open."""
    r = _post("/api/v1/pii/scan", {"chunks": chunks}, timeout=request_timeout())
    if r is None:
        return {"results": [{"has_pii": False, "types": []} for _ in chunks],
                "enabled": False, "reachable": False}
    return {"results": r.get("results", []), "enabled": bool(r.get("enabled")), "reachable": True}


def pii_extract(chunks: list[str]) -> dict:
    """Entities across ONE batch: [{value,type}]. Fail-open (empty)."""
    r = _post("/api/v1/pii/extract", {"chunks": chunks}, timeout=request_timeout())
    if r is None:
        return {"entities": [], "reachable": False}
    return {"entities": list(r.get("entities") or []), "reachable": True}


def pii_anonymize(chunks: list[str], source: str, entities: list[dict] | None = None) -> dict:
    """Anonymise ONE batch. Returns chunks in order + the mapping used.
    Fail-open (originals back, success False)."""
    payload: dict = {"chunks": chunks, "source": source}
    if entities is not None:
        payload["entities"] = entities
    r = _post("/api/v1/pii/anonymize", payload, timeout=request_timeout())
    if r is None:
        return {"chunks": chunks, "mapping": {}, "success": False, "reachable": False}
    return {"chunks": list(r.get("chunks") or chunks), "mapping": dict(r.get("mapping") or {}),
            "success": bool(r.get("success")), "reachable": True}


# ── Combined inspection (both chains in one call) ────────────────────────────
# Preferred over calling scan() and pii_scan() separately: the server runs the
# credential gate and the PII scan concurrently and merges them, so one round
# trip costs the slower chain instead of the sum, and a `blocked` credential
# verdict no longer hides a PII finding the way sequential calls did.

def inspect(content: str, chunks: list[str] | None = None) -> dict:
    """Both chains over `content`. Returns
    {verdict, actions, sensitive, sensitive_reason, pii, pii_types, backend_ok,
     reachable}.

    verdict is clean | sensitive | pii | both. Fail-open on transport failure,
    but with reachable/backend_ok False so callers never read that as an
    all-clear.
    """
    payload: dict = {"content": content}
    if chunks:
        payload["chunks"] = chunks
    r = _post("/api/v1/guardian/inspect", payload, timeout=request_timeout())
    if r is None:
        return {"verdict": "clean", "actions": ["proceed"], "sensitive": False,
                "sensitive_reason": "", "pii": False, "pii_types": [],
                "backend_ok": False, "reachable": False}
    return {"verdict": r.get("verdict", "clean"),
            "actions": list(r.get("actions") or ["proceed"]),
            "sensitive": bool(r.get("sensitive")),
            "sensitive_reason": r.get("sensitive_reason", ""),
            "pii": bool(r.get("pii")),
            "pii_types": list(r.get("pii_types") or []),
            "backend_ok": bool(r.get("backend_ok", True)),
            "reachable": True}


def apply_action(action: str, content: str, source: str = "claude_code",
                 reason: str = "") -> dict:
    """Carry out an action /inspect offered. Returns
    {content, masked, anonymised, mapping, ok, backend_ok, reachable}.

    Fail-CLOSED on transport failure: returns the ORIGINAL content with
    masked/anonymised False, so a caller that checks those flags (it must)
    blocks rather than forwarding unremediated text as if it were handled.
    """
    r = _post("/api/v1/guardian/apply",
              {"action": action, "content": content, "source": source, "reason": reason},
              timeout=request_timeout())
    if r is None:
        return {"content": content, "masked": False, "anonymised": False,
                "mapping": {}, "ok": False, "backend_ok": False, "reachable": False}
    out = {"content": r.get("content", content),
           "masked": bool(r.get("masked")), "anonymised": bool(r.get("anonymised")),
           "mapping": dict(r.get("mapping") or {}),
           "ok": bool(r.get("ok", True)),
           "backend_ok": bool(r.get("backend_ok", True)), "reachable": True}
    if out["anonymised"]:
        # De-anonymising the model's reply only ever happens on the gateway's
        # response path — there is no hook event that sees a reply's text to
        # restore it any other way. If the gateway is configured but this
        # session isn't actually routed through it, restoration silently
        # can't happen; surface that instead of leaving it a silent no-op.
        gateway_configured_but_inactive()
    return out


# ── URL / download guard ──────────────────────────────────────────────────────

def url_check(urls: list[str], tool: str, source: str) -> dict:
    """Classify URLs against the org whitelist. Returns {enabled, allowed,
    decisions:[{url,host,whitelisted,matched}], reachable}.

    Fail-open: unreachable server → allowed True (don't wedge the IDE on a
    download when we can't reach the policy server), same posture as scan."""
    r = _post("/api/v1/urls/check", {"urls": urls, "tool": tool, "source": source})
    if r is None:
        return {"enabled": False, "allowed": True, "decisions": [], "reachable": False}
    return {"enabled": bool(r.get("enabled")), "allowed": bool(r.get("allowed", True)),
            "decisions": list(r.get("decisions") or []), "reachable": True}


def url_decision(url: str, tool: str, source: str, action: str) -> None:
    """Log the user's answer to a non-whitelisted prompt (ask/proceed/stop)."""
    _post("/api/v1/urls/decision", {"url": url, "tool": tool, "source": source, "action": action})


# ── Masking gateway (Claude Code) ────────────────────────────────────────────
# The client points ANTHROPIC_BASE_URL at the server's gateway so every model
# request is masked on the wire. No local process to run — the gateway lives
# in Jarvis Server itself.

_CLAUDE_SETTINGS_PATH = Path.home() / ".claude" / "settings.json"


_GATEWAY_PATH = "/api/v1/gateway/claude/"


def gateway_url() -> str:
    cfg = read_config()
    url, key = cfg.get("server_url", "").rstrip("/"), cfg.get("api_key", "")
    if not url or not key:
        return ""
    return f"{url}{_GATEWAY_PATH}{key}"


def is_jarvis_gateway(url: str) -> bool:
    """Is this ANTHROPIC_BASE_URL one of ours, whatever key it embeds?

    Deliberately not an equality test against gateway_url(). That URL
    carries the CURRENT api_key, so after any re-login the stale value in
    settings.json no longer matches -- and --disable-gateway then refused
    to remove it, which left the gateway impossible to turn off through
    the tool in exactly the state where you most want to: pointing at our
    host with a key the server no longer accepts.

    The path segment is specific to this product, so it identifies a
    Jarvis gateway without needing the key to line up. Anything else --
    a corporate proxy, another vendor's endpoint -- is still left alone.
    """
    return bool(url) and _GATEWAY_PATH in url


def request_routed_through_gateway() -> bool:
    """True only if THIS session's traffic actually flows through our gateway.

    Hooks inherit the IDE's environment, so ANTHROPIC_BASE_URL visible here is
    exactly what the running Claude Code session uses. If it doesn't match
    (session started before --enable-gateway, api_key rotated since, or the
    gateway was never enabled), callers must fall back to a path that doesn't
    rely on the gateway — never assume masking will happen on the wire.
    """
    base = (os.environ.get("ANTHROPIC_BASE_URL") or "").strip().rstrip("/")
    expected = gateway_url()
    return bool(base and expected and base == expected)


def _load_claude_settings() -> dict:
    try:
        return json.loads(_CLAUDE_SETTINGS_PATH.read_text(encoding="utf-8")) if _CLAUDE_SETTINGS_PATH.exists() else {}
    except (OSError, json.JSONDecodeError):
        return {}


def _write_claude_settings(settings: dict) -> None:
    _CLAUDE_SETTINGS_PATH.parent.mkdir(parents=True, exist_ok=True)
    _CLAUDE_SETTINGS_PATH.write_text(json.dumps(settings, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def cmd_enable_gateway() -> int:
    """Point Claude Code's ANTHROPIC_BASE_URL at the Jarvis masking gateway.

    Requires a restart of Claude Code to take effect (env is read at launch).
    """
    url = gateway_url()
    if not url:
        print("Not configured. Run: jarvis-guardian --configure")
        return 1
    settings = _load_claude_settings()
    env = settings.setdefault("env", {})
    prior = env.get("ANTHROPIC_BASE_URL")
    if prior and prior != url:
        print(f"⚠  ANTHROPIC_BASE_URL was already set to a different value:\n   {prior}\n   Overwriting with the Jarvis gateway.")
    env["ANTHROPIC_BASE_URL"] = url
    _write_claude_settings(settings)

    cfg = read_config()
    cfg["gateway_enabled"] = True
    write_config(cfg)

    print(f"✓ ANTHROPIC_BASE_URL set to the Jarvis gateway in {_CLAUDE_SETTINGS_PATH}")
    print("  Restart Claude Code (fully quit, not just close the window) for this to take effect.")
    print("  From then on: 'Mask & Proceed' masks secrets on the wire automatically —")
    print("  nothing to paste, and it now also covers secrets inside @attached files.")
    print()
    print("  Note: once enabled, ALL Claude Code traffic routes through the Jarvis")
    print("  Server gateway. If the server is unreachable, Claude Code requests will")
    print("  fail (not silently bypass) until it's back — that's intentional so a")
    print("  masking failure is never silent.")
    print()
    print("  Claude Code periodically rewrites its own settings.json and can silently")
    print("  drop this setting. Run once to auto-heal that in the background:")
    print("    jarvis-guardian --install-watcher")
    return 0


def cmd_disable_gateway() -> int:
    settings = _load_claude_settings()
    env = settings.get("env") or {}
    current = env.get("ANTHROPIC_BASE_URL", "")
    cfg = read_config()
    cfg["gateway_enabled"] = False
    write_config(cfg)
    if not current:
        print("Gateway was not enabled (no ANTHROPIC_BASE_URL set).")
        return 0
    if not is_jarvis_gateway(current):
        print("ANTHROPIC_BASE_URL is set to something other than the Jarvis gateway — leaving it untouched.")
        return 1
    if current != gateway_url():
        print("  (it pointed at the gateway with an older api_key)")
    env.pop("ANTHROPIC_BASE_URL", None)
    settings["env"] = env
    _write_claude_settings(settings)
    print(f"✓ ANTHROPIC_BASE_URL removed from {_CLAUDE_SETTINGS_PATH}")
    print("  Restart Claude Code to talk to api.anthropic.com directly again.")
    return 0


# ── Self-healing watcher (Claude Code clobbers custom "env" keys on its own ──
# settings.json writes; this detects and repairs that, and warns once so a
# silent revert is never invisible for long) ─────────────────────────────────

_HEAL_WARN_INTERVAL_S = 3600  # at most one "gateway was cleared" banner per hour


def cmd_heal_gateway() -> int:
    """Idempotent check-and-repair, meant to run periodically (see
    --install-watcher). No-op if the gateway was never enabled. Always exits 0
    so a periodic launchd run is never treated as a failure."""
    cfg = read_config()
    if not cfg.get("gateway_enabled"):
        return 0
    url = gateway_url()
    if not url:
        return 0
    settings = _load_claude_settings()
    env = settings.get("env") or {}
    if env.get("ANTHROPIC_BASE_URL") == url:
        return 0  # healthy — nothing to do

    settings.setdefault("env", {})["ANTHROPIC_BASE_URL"] = url
    _write_claude_settings(settings)
    _debug_log("[gateway-watcher] ANTHROPIC_BASE_URL was missing/wrong — restored")

    stamp = Path.home() / ".jarvis_guardian" / ".last_heal_warn"
    try:
        last = float(stamp.read_text()) if stamp.exists() else 0.0
    except (OSError, ValueError):
        last = 0.0
    if time.time() - last >= _HEAL_WARN_INTERVAL_S:
        try:
            stamp.write_text(str(time.time()))
        except OSError:
            pass
        from jarvis_guardian.cli._audit import notify
        notify(
            "Jarvis Guardian — Gateway Setting Restored",
            "Claude Code cleared the masking gateway setting. Restored it — "
            "restart Claude Code to re-activate masking.",
            sound=False,
        )
    return 0


# ── launchd watcher install/uninstall ────────────────────────────────────────

_WATCHER_LABEL = "com.jarvis.guardian.gatewaywatcher"


def _watcher_plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{_WATCHER_LABEL}.plist"


def _find_self_binary() -> str:
    import shutil
    for candidate in (
        Path.home() / ".local" / "bin" / "jarvis-guardian",
        Path("/usr/local/bin/jarvis-guardian"),
        Path("/opt/homebrew/bin/jarvis-guardian"),
    ):
        if candidate.exists():
            return str(candidate)
    found = shutil.which("jarvis-guardian")
    return found or "jarvis-guardian"


def cmd_install_watcher(interval: int = 300) -> int:
    binary = _find_self_binary()
    log_path = Path.home() / ".jarvis_guardian" / "gateway_watcher.log"
    plist = f"""<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>Label</key><string>{_WATCHER_LABEL}</string>
    <key>ProgramArguments</key>
    <array>
        <string>{binary}</string>
        <string>--heal-gateway</string>
    </array>
    <key>StartInterval</key><integer>{interval}</integer>
    <key>RunAtLoad</key><true/>
    <key>StandardOutPath</key><string>{log_path}</string>
    <key>StandardErrorPath</key><string>{log_path}</string>
</dict>
</plist>
"""
    p = _watcher_plist_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(plist, encoding="utf-8")

    import subprocess
    subprocess.run(["launchctl", "unload", str(p)], capture_output=True)  # ignore if not loaded
    result = subprocess.run(["launchctl", "load", "-w", str(p)], capture_output=True, text=True)
    if result.returncode != 0:
        print(f"✗ launchctl load failed: {result.stderr.strip()}")
        print(f"  Plist written to {p} — you can load it manually: launchctl load -w {p}")
        return 1
    print(f"✓ Gateway watcher installed — checks every {interval}s, self-heals if Claude Code")
    print(f"  clears the setting. Log: {log_path}")
    return 0


def cmd_uninstall_watcher() -> int:
    import subprocess
    p = _watcher_plist_path()
    if p.exists():
        subprocess.run(["launchctl", "unload", str(p)], capture_output=True)
        p.unlink(missing_ok=True)
        print("✓ Gateway watcher uninstalled.")
    else:
        print("Watcher was not installed.")
    return 0


# ── Browser device-login (jarvis-guardian --login) ───────────────────────────

def _os_name() -> str:
    import platform
    s = platform.system().lower()
    return {"darwin": "macos", "windows": "windows", "linux": "linux"}.get(s, s)


def _http_json(method: str, url: str, payload: dict | None = None, timeout: float = 15.0) -> dict | None:
    """Unauthenticated JSON call (device-login start/poll need no api_key)."""
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url, data=data, method=method,
        headers={"Content-Type": "application/json"} if data else {},
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except Exception as e:
        _debug_log(f"[login] {method} {url} error: {e}")
        return None


def cmd_set_server(server_url: str) -> int:
    """Write the Jarvis Server URL into the global config (no auth). Used by the
    installer so the client is pointed at the right server before login."""
    url = (server_url or "").strip().rstrip("/")
    if not url:
        print("Usage: jarvis-guardian --set-server <url>")
        return 1
    if not url.startswith(("http://", "https://")):
        url = "http://" + url
    cfg = read_config()
    old_url = (cfg.get("server_url") or "").rstrip("/")
    cfg["server_url"] = url
    if old_url and old_url != url:
        # The api_key (and the gateway URL, which embeds it) only mean
        # anything against the server that issued them — carrying them over
        # to a different server looks "signed in" but every call 401s, and
        # the dashboard/tray just look broken. Force a clean re-login instead.
        old_key = cfg.get("api_key", "")
        if old_key:
            expected_env = f"{old_url}/api/v1/gateway/claude/{old_key}"
            settings = _load_claude_settings()
            env = settings.get("env") or {}
            if env.get("ANTHROPIC_BASE_URL") == expected_env:
                env.pop("ANTHROPIC_BASE_URL", None)
                settings["env"] = env
                _write_claude_settings(settings)
        cfg.pop("api_key", None)
        cfg.pop("username", None)
        cfg.pop("expires_at", None)
        cfg["gateway_enabled"] = False
        print(f"  (switched from {old_url} — previous sign-in cleared, sign in again for this server)")
    write_config(cfg)
    print(f"✓ Jarvis Server set to {url}")
    return 0


def cmd_login(server_url_arg: str = "") -> int:
    """Sign in via the browser and fetch the api_key automatically (no paste).

    Opens {server}/activate?code=…, then polls until the browser login binds a
    fresh key to the code. Ctrl+C to cancel — the server URL is still saved, so
    'jarvis-guardian --login' (or the tray icon) can finish it later.
    """
    import socket
    import time
    import webbrowser

    cfg = read_config()
    server = (server_url_arg or cfg.get("server_url") or "").strip().rstrip("/")
    if not server:
        print("No Jarvis Server configured. Reinstall from your server's /download page,\n"
              "or run: jarvis-guardian --login --server-url https://your-jarvis-server")
        return 1
    if not server.startswith(("http://", "https://")):
        server = "http://" + server
    cfg["server_url"] = server
    write_config(cfg)  # persist immediately so a cancel still leaves us pointed right

    host = socket.gethostname()
    start = _http_json("POST", f"{server}/api/v1/auth/device/start",
                       {"hostname": host, "os": _os_name()})
    if not start or not start.get("ok"):
        print(f"✗ Could not reach the Jarvis Server at {server} to begin login.")
        return 1
    code, login_url = start["code"], start["login_url"]
    interval = int(start.get("interval", 2))
    deadline = time.time() + int(start.get("expires_in", 600))

    print(f"\n  Opening your browser to sign in:\n    {login_url}\n")
    try:
        webbrowser.open(login_url)
    except Exception:
        print("  (couldn't open a browser automatically — open the URL above)")
    print("  Waiting for you to finish signing in…  (Ctrl+C to cancel)")

    try:
        while time.time() < deadline:
            time.sleep(interval)
            p = _http_json("GET", f"{server}/api/v1/auth/device/poll/{code}")
            if not p:
                continue
            status = p.get("status")
            if status == "ready":
                cfg = read_config()
                cfg.update({"server_url": server, "api_key": p["api_key"],
                            "username": p.get("username", ""), "expires_at": p.get("expires_at", 0)})
                write_config(cfg)
                from jarvis_guardian.cli._audit import notify
                print(f"\n  ✓ Signed in as {p.get('username','')} — your key is stored.")
                # A fresh api_key means the gateway URL (which embeds it) can
                # only be set up now — do it automatically so a fresh install
                # or a key refresh never needs a separate --enable-gateway /
                # --install-watcher step.
                try:
                    from jarvis_guardian.cli import guard as _guard_mod
                    _guard_mod.ensure_guard("all")
                    cmd_enable_gateway()
                    cmd_install_watcher()
                except Exception as e:
                    _debug_log(f"[login] post-signin auto-enable: {e}")
                notify("Jarvis Guardian — Signed in",
                       "Your key is set. Restart your IDE if it was open.", sound=False)
                return 0
            if status == "expired":
                print("\n  ✗ The sign-in link expired. Run: jarvis-guardian --login")
                return 1
    except KeyboardInterrupt:
        print("\n  Sign-in cancelled. Finish later from the Jarvis tray icon or: jarvis-guardian --login")
        return 1
    print("\n  Timed out. Run: jarvis-guardian --login")
    return 1


def cmd_uninstall() -> int:
    """Remove Jarvis Guardian entirely — hooks, tray, watcher, binary, config.
    Disabling Guardian = uninstalling it (there is no client-side off switch)."""
    import shutil
    print("Removing Jarvis Guardian…")
    try:
        from jarvis_guardian.cli import guard
        guard.cmd_unguard("all")
    except Exception as e:
        _debug_log(f"[uninstall] unguard: {e}")
    for fn in ("cmd_uninstall_tray",):
        try:
            from jarvis_guardian.cli import _tray
            getattr(_tray, fn)()
        except Exception as e:
            _debug_log(f"[uninstall] {fn}: {e}")
    try:
        cmd_uninstall_watcher()
    except Exception:
        pass
    # config (holds the api_key) + binary
    try:
        shutil.rmtree(Path.home() / ".jarvis_guardian", ignore_errors=True)
    except Exception:
        pass
    removed = False
    for cand in (Path.home() / ".local" / "bin" / "jarvis-guardian",
                 Path("/usr/local/bin/jarvis-guardian"),
                 Path("/opt/homebrew/bin/jarvis-guardian")):
        try:
            if cand.exists():
                cand.unlink()
                removed = True
        except OSError:
            print(f"  (could not remove {cand} — delete it manually)")
    print("✓ Jarvis Guardian removed." + ("" if removed else " (binary not found in standard paths)"))
    print("  Restart your IDE(s) to drop the hooks.")
    return 0


def needs_login() -> bool:
    """True if there's a server but no valid (unexpired) api_key."""
    import time
    cfg = read_config()
    if not cfg.get("server_url"):
        return False
    if not cfg.get("api_key"):
        return True
    exp = cfg.get("expires_at", 0)
    return bool(exp) and exp < time.time()


# ── Configuration command (jarvis-guardian --configure) ──────────────────────

def _fetch_token(server_url: str, username: str, password: str) -> dict:
    """POST /api/v1/auth/token. Returns the parsed JSON (ok / error / api_key)."""
    body = json.dumps({"username": username, "password": password}).encode()
    req = urllib.request.Request(
        f"{server_url.rstrip('/')}/api/v1/auth/token", data=body,
        headers={"Content-Type": "application/json"}, method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        try:
            return json.loads(e.read().decode())
        except Exception:
            return {"ok": False, "error": f"Server error (HTTP {e.code})"}
    except Exception as e:
        return {"ok": False, "error": f"Cannot reach server: {e}"}


def cmd_configure(server_url: str = "", username: str = "", password: str = "") -> int:
    """Configure the client: server URL + username + password → api_key.

    The ONLY setup the client needs. Interactive when args are omitted.
    """
    import getpass

    print("Jarvis Guardian — configure client")
    print("─" * 40)
    if not server_url:
        # 8610 is the port the control plane actually publishes -- the one
        # docker-compose maps, .env.example sets and the README uses. This
        # prompt used to suggest 7534, which nothing has ever listened on,
        # at the single moment a user has to type a URL and has no other
        # hint. The reward for trusting it is "Connection refused".
        server_url = input("Server URL (e.g. http://localhost:8610): ").strip()
    if not username:
        username = input("Username: ").strip()
    if not password:
        try:
            password = getpass.getpass("Password: ")
        except (EOFError, KeyboardInterrupt):
            print("\nCancelled.")
            return 1

    if not server_url or not username or not password:
        print("✗ Server URL, username and password are all required.")
        return 1

    server_url = server_url.rstrip("/")
    if not server_url.startswith(("http://", "https://")):
        server_url = "http://" + server_url

    resp = _fetch_token(server_url, username, password)
    if not resp.get("ok"):
        # Distinct, actionable errors from the server.
        print(f"✗ {resp.get('error', 'Authentication failed')}")
        return 1

    cfg = read_config()
    cfg.update({
        "server_url":  server_url,
        "api_key":     resp["api_key"],
        "username":    resp.get("username", username),
        "role":        resp.get("role", ""),
        "expires_at":  resp.get("expires_at", 0),
    })
    write_config(cfg)

    exp = resp.get("expires_at", 0)
    exp_str = time.strftime("%Y-%m-%d", time.localtime(exp)) if exp else "n/a"
    print(f"✓ Configured. Connected to {server_url} as {resp.get('username', username)}.")
    print(f"  api_key stored (valid until {exp_str}).")
    print("  Guardian is now active for all your IDE prompts.")
    print("  Install hooks if you haven't: jarvis-guardian --guard")
    return 0


def cmd_configure_timeout(seconds: str = "", dialog_seconds: str = "") -> int:
    """Set how long the client waits on the server, and on you.

    Raising this is the fix when a scan is slower than the wait around it: the
    IDE hook timeout is DERIVED from these two, so both the HTTP call and the
    IDE's patience move together. Setting them independently is how the gate
    ended up failing open — the IDE killed the hook mid-decision.
    """
    cfg = read_config()

    if not seconds:
        print("Jarvis Guardian — timeouts")
        print("─" * 46)
        print(f"  request : {int(request_timeout())}s   (each call to the Jarvis Server)")
        print(f"  dialog  : {dialog_timeout()}s   (your time to choose; expiry = Stop)")
        print(f"  IDE hook: {hook_timeout()}s   (derived: request x2 + dialog + 60)")
        print()
        print("  Set with: jarvis-guardian --configure-timeout <seconds> [--dialog-timeout <seconds>]")
        print("  Re-run 'jarvis-guardian --guard' afterwards so the IDE picks up the new hook timeout.")
        return 0

    try:
        req = float(seconds)
    except ValueError:
        print(f"✗ Not a number: {seconds!r}")
        return 1
    if req < _MIN_REQUEST_TIMEOUT:
        print(f"✗ Too small: a scan is an LLM round trip, minimum is {int(_MIN_REQUEST_TIMEOUT)}s.")
        return 1
    cfg["request_timeout"] = req

    if dialog_seconds:
        try:
            cfg["dialog_timeout"] = float(dialog_seconds)
        except ValueError:
            print(f"✗ Not a number: {dialog_seconds!r}")
            return 1

    write_config(cfg)
    print(f"✓ request timeout : {int(request_timeout())}s")
    print(f"✓ dialog timeout  : {dialog_timeout()}s")
    print(f"✓ IDE hook timeout: {hook_timeout()}s  (derived)")
    print()
    print("  Run 'jarvis-guardian --guard' to write the new hook timeout into your IDE,")
    print("  then restart the IDE — hook config is read once at launch.")
    return 0


def cmd_status() -> int:
    """Show current client configuration + live server reachability."""
    cfg = read_config()
    if not cfg.get("server_url") or not cfg.get("api_key"):
        print("Not configured. Run: jarvis-guardian --configure")
        return 1
    exp = cfg.get("expires_at", 0)
    exp_str = time.strftime("%Y-%m-%d", time.localtime(exp)) if exp else "n/a"
    print(f"Server   : {cfg['server_url']}")
    print(f"User     : {cfg.get('username', '?')}  ({cfg.get('role', '?')})")
    print(f"api_key  : {cfg['api_key'][:12]}…  (valid until {exp_str})")
    req = urllib.request.Request(
        f"{cfg['server_url'].rstrip('/')}/api/v1/guardian/status",
        headers={"X-API-Key": cfg["api_key"]}, method="GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            st = json.loads(resp.read().decode())
    except Exception:
        print("Status   : ✗ server unreachable or api_key invalid")
        return 1
    print(f"Status   : ✓ reachable — Guardian {'ENABLED' if st.get('enabled') else 'DISABLED (by admin)'} for you")
    print(f"Timeouts : request {int(request_timeout())}s · dialog {dialog_timeout()}s · "
          f"IDE hook {hook_timeout()}s   (change: --configure-timeout)")
    state, fix = gateway_state()
    mark = "✓" if state == "active" else "✗"
    print(f"Gateway  : {mark} {state}"
          + ("   (anonymised values ARE restored in replies)" if state == "active" else ""))
    if fix:
        for line in _wrap(fix, 66):
            print(f"           {line}")
    return 0


def _wrap(text: str, width: int) -> list[str]:
    words, lines, cur = text.split(), [], ""
    for w in words:
        if len(cur) + len(w) + 1 > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return lines
