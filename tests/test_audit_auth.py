"""
The audit endpoint authenticates, and the client must send its key.

`POST /api/v1/ingest` used to be open. Anyone who could reach the server
could write whatever they liked into the record a security owner reviews —
and the server took the username straight from the body, so entries could be
attributed to anyone. The server now requires a key and derives the username
from it; these tests pin the client's half of that.
"""
from __future__ import annotations

import json

from jarvis_guardian.cli import _audit


def _config(tmp_path, monkeypatch, cfg):
    home = tmp_path / "home"
    (home / ".jarvis_guardian").mkdir(parents=True)
    (home / ".jarvis_guardian" / "config.json").write_text(json.dumps(cfg))
    monkeypatch.setattr(_audit.Path, "home", staticmethod(lambda: home))


def test_the_event_carries_the_api_key(tmp_path, monkeypatch):
    _config(tmp_path, monkeypatch,
            {"server_url": "https://guardian.example.com", "api_key": "jgk_abc123"})
    sent = {}

    class _Resp:
        def __enter__(self): return self
        def __exit__(self, *a): return False

    def _fake_urlopen(req, timeout=None):
        sent["url"] = req.full_url
        sent["headers"] = {k.lower(): v for k, v in req.header_items()}
        return _Resp()

    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", _fake_urlopen)

    _audit._post_to_audit_server({"hook": "UserPromptSubmit", "source": "claude_code"})

    assert sent["url"].endswith("/api/v1/ingest"), sent["url"]
    assert sent["headers"].get("x-api-key") == "jgk_abc123", sent["headers"]


def test_no_key_means_the_event_is_dropped_not_sent_unauthenticated(tmp_path, monkeypatch):
    """An unconfigured client should stay silent rather than fire a request
    that the server will reject — and rather than fail the hook it runs in."""
    _config(tmp_path, monkeypatch, {"server_url": "https://guardian.example.com"})
    calls = []

    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda *a, **k: calls.append(a) or (_ for _ in ()).throw(
                            AssertionError("sent an unauthenticated audit event")))

    _audit._post_to_audit_server({"hook": "UserPromptSubmit"})
    assert calls == []


def test_no_server_configured_is_silent(tmp_path, monkeypatch):
    _config(tmp_path, monkeypatch, {"api_key": "jgk_abc123"})
    monkeypatch.delenv("JARVIS_AUDIT_URL", raising=False)

    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen",
                        lambda *a, **k: (_ for _ in ()).throw(
                            AssertionError("posted with no server configured")))

    _audit._post_to_audit_server({"hook": "UserPromptSubmit"})
