"""
Client-side PII pipeline — chunking, batching, and the scan → extract →
anonymise flow against the Jarvis Server.

Used for the typed prompt and attached-file content. Tool/MCP results go
through _toolscan.review_and_remediate instead (shape-preserving, and it
asks before remediating rather than anonymising/redacting silently) — see
that module's docstring for why tool results need different handling than a
typed prompt does.

Separate module from _context/_toolscan on purpose: PII is its own pipeline
(own endpoints, own agents server-side) — this file is its only client home.
"""
from __future__ import annotations

import json
import time
from pathlib import Path

from jarvis_guardian.cli import _server
from jarvis_guardian.cli._audit import _debug_log

_CONFIG_CACHE = Path.home() / ".jarvis_guardian" / "pii_config.json"
_CONFIG_TTL_S = 600.0          # re-fetch org config at most every 10 minutes
_MAX_CHUNKS_PER_TEXT = 50      # cap per text — beyond this, the tail is skipped


def get_config() -> dict:
    """{enabled, chunk_chars, batch_size} — server-served, disk-cached."""
    try:
        if _CONFIG_CACHE.exists():
            cached = json.loads(_CONFIG_CACHE.read_text(encoding="utf-8"))
            if time.time() - cached.get("fetched_at", 0) < _CONFIG_TTL_S:
                return cached
    except (OSError, json.JSONDecodeError):
        pass
    cfg = _server.pii_config()
    if cfg.get("reachable"):
        try:
            _CONFIG_CACHE.write_text(
                json.dumps({**cfg, "fetched_at": time.time()}), encoding="utf-8")
        except OSError:
            pass
    return cfg


def _chunks(text: str, chunk_chars: int) -> list[str]:
    return [text[i:i + chunk_chars]
            for i in range(0, len(text), chunk_chars)][:_MAX_CHUNKS_PER_TEXT]


def _batches(chunks: list[str], batch_size: int):
    for i in range(0, len(chunks), batch_size):
        yield chunks[i:i + batch_size]


def scan_texts(texts: list[str]) -> dict:
    """Scan every text (chunked, batched). {has_pii, types, enabled, reachable}."""
    cfg = get_config()
    if not cfg["enabled"]:
        return {"has_pii": False, "types": [], "enabled": False, "reachable": cfg.get("reachable", True)}
    all_chunks: list[str] = []
    for t in texts:
        if t and t.strip():
            all_chunks.extend(_chunks(t, cfg["chunk_chars"]))
    if not all_chunks:
        return {"has_pii": False, "types": [], "enabled": True, "reachable": True}
    types: set[str] = set()
    reachable = True
    for batch in _batches(all_chunks, cfg["batch_size"]):
        r = _server.pii_scan(batch)
        reachable = reachable and r["reachable"]
        for res in r["results"]:
            if res.get("has_pii"):
                types.update(res.get("types") or [])
    _debug_log(f"[pii] scan texts={len(texts)} chunks={len(all_chunks)} "
               f"pii={bool(types)} types={sorted(types)}")
    return {"has_pii": bool(types), "types": sorted(types), "enabled": True, "reachable": reachable}


def anonymize_texts(texts: list[str], source: str) -> dict:
    """Extract entities across all texts, then anonymise every chunk (both
    steps batched). Returns {texts: [...same order...], mapping, success,
    reachable}. success False means at least one entity could not be
    confirmed anonymised — callers decide their fail policy.
    """
    cfg = get_config()
    if not cfg["enabled"]:
        return {"texts": texts, "mapping": {}, "success": False, "enabled": False, "reachable": True}
    per_text_chunks = [_chunks(t, cfg["chunk_chars"]) if t else [] for t in texts]
    all_chunks = [c for chunks in per_text_chunks for c in chunks]
    if not all_chunks:
        return {"texts": texts, "mapping": {}, "success": True, "enabled": True, "reachable": True}

    # Pass 1 — extract entities over every batch, dedupe by value.
    entities: list[dict] = []
    seen: set[str] = set()
    reachable = True
    for batch in _batches(all_chunks, cfg["batch_size"]):
        r = _server.pii_extract(batch)
        reachable = reachable and r["reachable"]
        for e in r["entities"]:
            if e.get("value") and e["value"] not in seen:
                seen.add(e["value"])
                entities.append(e)

    if not entities:
        # Scan said PII but extraction found nothing verbatim — treat as NOT
        # confirmed anonymised rather than silently passing content through.
        _debug_log("[pii] anonymize: scan hit but 0 entities extracted")
        return {"texts": texts, "mapping": {}, "success": False, "enabled": True, "reachable": reachable}

    # Pass 2 — anonymise every batch with the shared entity list; the server
    # keeps replacements consistent across batches via the user's pool.
    out_chunks: list[str] = []
    mapping: dict[str, str] = {}
    success = True
    for batch in _batches(all_chunks, cfg["batch_size"]):
        r = _server.pii_anonymize(batch, source, entities)
        reachable = reachable and r["reachable"]
        success = success and r["success"]
        mapping.update(r["mapping"])
        out_chunks.extend(r["chunks"])

    # Reassemble texts from their chunk runs.
    out_texts: list[str] = []
    idx = 0
    for chunks in per_text_chunks:
        out_texts.append("".join(out_chunks[idx:idx + len(chunks)]))
        idx += len(chunks)
    _debug_log(f"[pii] anonymize texts={len(texts)} chunks={len(all_chunks)} "
               f"entities={len(entities)} success={success}")
    return {"texts": out_texts, "mapping": mapping, "success": success,
            "enabled": True, "reachable": reachable}
