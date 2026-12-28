"""`jarvis-guardian --security-scan`: scan this project, report on the server.

What it does, in order: work out whose machine this is and which project
this is, walk the folder, send the files to the server in batches, and
print the URL of the report.

WHY THE FILES GO TO THE SERVER. Detection lives there -- the regex bank,
the validators and the seven-model NER ensemble are server-side, and
shipping them to every laptop is neither possible nor desirable. The agent
is the thing that can read the developer's disk; the server is the thing
that can tell a PAN from a serial number.

WHAT COMES BACK AND WHAT IS KEPT. The server stores file paths, line
numbers, entity types, severities and a MASKED preview. It does not store
the file contents it was sent, and it does not store a detected value. The
report is meant to be shared, so it must not be a second copy of the
secrets it is reporting.

IDENTITY. A report is addressed by username, email and device id. The
device id is a stable per-machine identifier, written once to the agent's
own config: it is what lets the printed link open a report on a machine
that has not signed in to the dashboard.

Batches are uploaded by a small thread pool. The server scans each batch
in parallel internally too, so the wire is the thing to keep busy; a
single-threaded upload of a large repository spends most of its time
waiting for round trips.
"""
from __future__ import annotations

import base64
import fnmatch
import json
import os
import platform
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

from jarvis_guardian.cli._server import _debug_log, read_config, write_config

# Keep these in step with the server's app/services/project_scan.py. They are
# duplicated rather than imported because the agent must not depend on the
# server package -- it is installed on developer laptops, not next to the
# models.
SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", "node_modules", "vendor", "venv", ".venv",
    "env", "__pycache__", ".mypy_cache", ".pytest_cache", ".ruff_cache",
    "dist", "build", "target", "out", ".next", ".nuxt", ".gradle",
    ".idea", ".vscode", "site-packages", ".terraform", "coverage",
    ".tox", ".eggs", "bower_components", ".cache", ".parcel-cache",
})
SKIP_GLOBS = (
    "*.min.js", "*.min.css", "*.map", "*.lock", "package-lock.json",
    "yarn.lock", "poetry.lock", "Pipfile.lock", "go.sum", "Cargo.lock",
    "*.pyc", "*.pyo", "*.so", "*.dylib", "*.dll", "*.exe", "*.bin",
    "*.zip", "*.tar", "*.gz", "*.bz2", "*.xz", "*.7z", "*.rar",
    "*.ico", "*.mp3", "*.mp4", "*.avi", "*.mov", "*.woff", "*.woff2",
    "*.ttf", "*.eot", "*.class", "*.jar", "*.war", "*.o", "*.a",
)

# Documents: not text, but they hold text. These are uploaded as bytes and
# read by Tika on the server, because Tika is Java and cannot be embedded in
# a pip-installed agent. For these formats the file itself leaves the
# machine -- unlike source files, where only decoded text is sent.
#
# This list and the server's must agree. They are duplicated rather than
# shared because the agent installs on its own, with no server package to
# import; the server re-checks every suffix it is handed.
DOC_SUFFIXES = frozenset({
    ".docx", ".doc", ".docm", ".dotx",
    ".xlsx", ".xls", ".xlsm", ".xltx",
    ".pptx", ".ppt", ".pptm", ".potx",
    ".odt", ".ods", ".odp", ".rtf",
    ".pages", ".numbers", ".key",
    ".pdf",
    ".png", ".jpg", ".jpeg", ".tif", ".tiff", ".bmp", ".gif", ".webp",
    ".eml", ".msg",
})

MAX_FILE_BYTES = 1_000_000
# A document is read whole -- a PDF's text is not in its first megabyte the
# way a source file's secrets are.
MAX_DOC_BYTES = 25_000_000
MIN_FILE_BYTES = 8
BATCH_FILES = 40
BATCH_BYTES = 4_000_000
# Documents go in their own, smaller batches: they are base64-encoded on the
# wire (a third larger again) and one of them can be 25 MB on its own.
DOC_BATCH_FILES = 4
DOC_BATCH_BYTES = 24_000_000
UPLOAD_WORKERS = 4
BATCH_TIMEOUT_S = 300


# ── Identity ────────────────────────────────────────────────────────────────

def device_id() -> str:
    """A stable id for this machine, created once and kept in the config.

    Not derived from hardware: a MAC address or a disk serial would be the
    same identifier a hundred other tools already fingerprint, and would
    follow a disk image onto another machine. A random id written once is
    stable where it matters and meaningless anywhere else.
    """
    cfg = read_config()
    did = cfg.get("device_id", "")
    if not did:
        did = f"dev_{uuid.uuid4().hex[:24]}"
        cfg["device_id"] = did
        try:
            write_config(cfg)
        except Exception as exc:
            _debug_log(f"[secscan] could not persist device_id: {exc}")
    return did


def _git(root: Path, *args: str) -> str:
    try:
        out = subprocess.run(["git", "-C", str(root), *args],
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() if out.returncode == 0 else ""
    except Exception:
        return ""


def _strip_credentials(url: str) -> str:
    """A remote URL may carry a token. It is not going in a report."""
    if "@" in url and "://" in url:
        scheme, rest = url.split("://", 1)
        return f"{scheme}://{rest.split('@', 1)[1]}"
    return url


def project_context(root: Path) -> dict:
    """Who, where, and which project -- everything the report is filed under."""
    remote = _strip_credentials(_git(root, "config", "--get", "remote.origin.url"))
    repo_name = ""
    if remote:
        path = urllib.parse.urlparse(
            remote if "://" in remote else "ssh://" + remote.replace(":", "/", 1)
        ).path
        repo_name = path.strip("/").removesuffix(".git")
    cfg = read_config()
    try:
        login = os.getlogin()
    except OSError:                      # no controlling terminal (cron, CI)
        login = os.environ.get("USER") or os.environ.get("USERNAME") or ""
    return {
        "project_name": root.name,
        "folder_path": str(root.resolve()),
        "repo_name": repo_name,
        "repo_url": remote,
        "repo_branch": _git(root, "rev-parse", "--abbrev-ref", "HEAD"),
        "device_id": device_id(),
        "hostname": socket.gethostname(),
        "os": f"{platform.system()} {platform.release()}",
        "username": cfg.get("username", "") or login,
        "email": cfg.get("email", "") or _git(root, "config", "--get", "user.email"),
    }


# ── Walking ─────────────────────────────────────────────────────────────────

def _skip(rel: str) -> bool:
    parts = Path(rel).parts
    if any(p in SKIP_DIRS for p in parts):
        return True
    return any(fnmatch.fnmatch(Path(rel).name, g) for g in SKIP_GLOBS)


def discover(root: Path) -> list[Path]:
    found: list[Path] = []
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if d not in SKIP_DIRS]
        for fn in filenames:
            p = Path(dirpath) / fn
            try:
                if p.is_symlink():
                    continue
                size = p.stat().st_size
            except OSError:
                continue
            if size < MIN_FILE_BYTES:
                continue
            if _skip(str(p.relative_to(root))):
                continue
            if is_document(p) and size > MAX_DOC_BYTES:
                continue
            found.append(p)
    return sorted(found)


def is_document(path: Path) -> bool:
    """True for a file whose text has to be extracted rather than decoded."""
    return path.suffix.lower() in DOC_SUFFIXES


def read_bytes(path: Path) -> bytes | None:
    """A document's bytes, for the server to extract text from."""
    try:
        raw = path.open("rb").read(MAX_DOC_BYTES + 1)
    except OSError:
        return None
    if len(raw) > MAX_DOC_BYTES or not raw:
        return None
    return raw


def read_text(path: Path) -> str | None:
    try:
        raw = path.open("rb").read(MAX_FILE_BYTES)
    except OSError:
        return None
    if b"\x00" in raw[:8192]:
        return None
    for enc in ("utf-8", "latin-1"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return None


def batches(root: Path, paths: list[Path]):
    """Group files into batches bounded by both count and bytes.

    Bytes matter more than count: forty 500 KB files is a 20 MB request the
    server will refuse, while forty 200-byte config files is nothing.

    Text and documents are batched separately. They have different size
    profiles -- a source file is kilobytes, a scanned PDF is megabytes --
    and mixing them means either tiny text batches or document batches the
    server rejects.
    """
    text_batch: list[dict] = []
    text_size = 0
    doc_batch: list[dict] = []
    doc_size = 0

    for p in paths:
        rel = str(p.relative_to(root))
        if is_document(p):
            raw = read_bytes(p)
            if raw is None:
                continue
            if doc_batch and (len(doc_batch) >= DOC_BATCH_FILES
                              or doc_size + len(raw) > DOC_BATCH_BYTES):
                yield doc_batch
                doc_batch, doc_size = [], 0
            doc_batch.append({
                "path": rel,
                "content": base64.b64encode(raw).decode("ascii"),
                "encoding": "base64",
            })
            doc_size += len(raw)
            continue

        text = read_text(p)
        if text is None:
            continue
        if text_batch and (len(text_batch) >= BATCH_FILES
                           or text_size + len(text) > BATCH_BYTES):
            yield text_batch
            text_batch, text_size = [], 0
        text_batch.append({"path": rel, "content": text, "encoding": "text"})
        text_size += len(text)

    if text_batch:
        yield text_batch
    if doc_batch:
        yield doc_batch


# ── Talking to the server ───────────────────────────────────────────────────

def _call(method: str, path: str, payload: dict | None = None,
          timeout: float = 60.0) -> dict | None:
    cfg = read_config()
    url, key = cfg.get("server_url", "").rstrip("/"), cfg.get("api_key", "")
    if not url or not key:
        return None
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"{url}{path}", data=data, method=method,
        headers={"Content-Type": "application/json", "X-API-Key": key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode())
    except urllib.error.HTTPError as e:
        body = ""
        try:
            body = e.read().decode()[:200]
        except Exception:
            pass
        _debug_log(f"[secscan] {path} HTTP {e.code} {body}")
        print(f"  ✗ server returned {e.code} for {path}", file=sys.stderr)
        return None
    except Exception as e:
        _debug_log(f"[secscan] {path} error: {e}")
        print(f"  ✗ cannot reach the server: {e}", file=sys.stderr)
        return None


# ── The command ─────────────────────────────────────────────────────────────

def _with_device(url: str, device: str) -> str:
    """Put the device id on the report link.

    The report is addressed by user id, email and device id, and on a
    machine that has not signed in to the dashboard the device id is the
    only one of the three the browser can present. Without it the link
    this command prints -- the first thing anyone clicks -- would 403 in
    exactly the case it exists for. The page stores it and strips it from
    the address bar.
    """
    if not url or not device:
        return url
    sep = "&" if "?" in url else "?"
    return f"{url}{sep}d={urllib.parse.quote(device)}"


def run(folder: str = "", *, quiet: bool = False) -> int:
    root = Path(folder or os.getcwd()).expanduser().resolve()
    if not root.is_dir():
        print(f"✗ not a folder: {root}", file=sys.stderr)
        return 2

    cfg = read_config()
    if not cfg.get("server_url") or not cfg.get("api_key"):
        print("✗ not configured. Run:  jarvis-guardian --configure", file=sys.stderr)
        return 2

    ctx = project_context(root)
    say = (lambda *a: None) if quiet else print

    say("Jarvis Guardian — security scan")
    say(f"  project : {ctx['project_name']}")
    say(f"  folder  : {ctx['folder_path']}")
    if ctx["repo_name"]:
        say(f"  repo    : {ctx['repo_name']} ({ctx['repo_branch'] or 'detached'})")
    say(f"  device  : {ctx['device_id']}  ({ctx['hostname']})")
    say(f"  user    : {ctx['username'] or '—'}  {ctx['email'] or ''}")

    started = _call("POST", "/api/v1/security-scan", ctx)
    if not started or not started.get("scan_id"):
        print("✗ could not start the scan on the server", file=sys.stderr)
        return 1
    scan_id = started["scan_id"]
    report_url = _with_device(started.get("report_url", ""), ctx["device_id"])

    say("\n  walking…", end="", flush=True)
    paths = discover(root)
    say(f" {len(paths)} file(s) to scan")
    if not paths:
        _call("POST", f"/api/v1/security-scan/{scan_id}/finish",
              {"files_seen": 0, "duration_ms": 0})
        say(f"\nNothing to scan.\nReport: {report_url}")
        return 0

    t0 = time.time()
    done = {"files": 0, "skipped": 0, "findings": 0, "batches": 0}
    todo = list(batches(root, paths))

    def send(batch: list[dict]) -> dict | None:
        return _call("POST", f"/api/v1/security-scan/{scan_id}/batch",
                     {"files": batch}, timeout=BATCH_TIMEOUT_S)

    with ThreadPoolExecutor(max_workers=UPLOAD_WORKERS) as pool:
        futures = {pool.submit(send, b): len(b) for b in todo}
        for fut in as_completed(futures):
            n = futures[fut]
            res = fut.result()
            done["batches"] += 1
            if res:
                done["files"] += res.get("files", n)
                done["skipped"] += res.get("skipped", 0)
                done["findings"] += res.get("findings", 0)
            if not quiet:
                pct = 100 * done["batches"] // max(1, len(todo))
                # Count skipped files in the numerator. Without them the
                # progress line stalls at "2/4" on a folder of documents
                # and reads like the scan quietly gave up.
                seen = done["files"] + done["skipped"]
                print(f"\r  scanning… {pct:3d}%  "
                      f"{seen}/{len(paths)} files  "
                      f"{done['findings']} finding(s)", end="", flush=True)
    say("")

    fin = _call("POST", f"/api/v1/security-scan/{scan_id}/finish",
                {"files_seen": len(paths),
                 "duration_ms": int((time.time() - t0) * 1000)})
    summary = (fin or {}).get("summary", {})
    report_url = _with_device((fin or {}).get("report_url", ""),
                              ctx["device_id"]) or report_url

    by_sev = summary.get("by_severity", {})
    total = summary.get("total", done["findings"])
    secrets = (summary.get("by_kind") or {}).get("secret", 0)

    say("")
    skipped = done["skipped"]
    if not total and not done["files"]:
        # Nothing was examined at all. A tick here would be a clean bill of
        # health for a scan that looked at nothing.
        say(f"✗ Nothing was scanned: all {skipped} file(s) could not be read.")
        say("  The report says why. This is not a clean result.")
    elif not total:
        say(f"✓ No secrets or sensitive data found in {done['files']} file(s).")
        # A clean verdict over files nobody could read is the one output
        # this tool must never print without a caveat.
        if skipped:
            say(f"  {skipped} file(s) could not be read and were NOT scanned."
                f" See the report.")
    else:
        say(f"⚠ {total} finding(s) across {summary.get('files_with_findings', 0)} file(s)"
            f" in {time.time() - t0:.1f}s")
        bits = [f"{by_sev[k]} {k}" for k in ("critical", "high", "medium", "low")
                if by_sev.get(k)]
        if bits:
            say(f"  {' · '.join(bits)}")
        if skipped:
            say(f"  {skipped} file(s) could not be read and were NOT scanned.")
        if secrets:
            say(f"  {secrets} credential(s) — rotate these, do not just delete the line")
    if report_url:
        say(f"\nReport: {report_url}")
    # Non-zero when a credential was found, so CI can gate on it.
    return 1 if secrets else 0
