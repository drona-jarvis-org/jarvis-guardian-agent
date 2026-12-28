"""The agent's --security-scan: what it walks, and what it reports itself as."""
import base64 as _b64
from pathlib import Path

import pytest

from jarvis_guardian.cli import _secscan

AWS_ID = "AKIA" + "1234567890ABCDEF"


@pytest.mark.parametrize("rel", [
    "node_modules/pkg/index.js", ".git/config", "dist/app.min.js",
    "yarn.lock", "img/logo.ico", "x/__pycache__/y.pyc", ".venv/lib/s.py",
])
def test_noise_is_skipped(rel):
    assert _secscan._skip(rel) is True


@pytest.mark.parametrize("rel", [
    "src/app.py", "README.md", ".env", "infra/main.tf", "conf/app.yaml",
])
def test_source_is_not_skipped(rel):
    assert _secscan._skip(rel) is False


def test_discover_prunes_dependency_trees(tmp_path):
    (tmp_path / "src").mkdir()
    (tmp_path / "src" / "a.py").write_text("x = 1\n" * 5)
    (tmp_path / "node_modules" / "p").mkdir(parents=True)
    (tmp_path / "node_modules" / "p" / "i.js").write_text("y = 2\n" * 5)

    found = {str(p.relative_to(tmp_path)) for p in _secscan.discover(tmp_path)}
    assert "src/a.py" in found
    assert not any("node_modules" in f for f in found)


def test_a_binary_file_is_not_sent(tmp_path):
    p = tmp_path / "x.bin"
    p.write_bytes(b"\x00\x01\x02binary")
    assert _secscan.read_text(p) is None


def test_batches_are_bounded_by_bytes_not_just_count(tmp_path):
    """Forty 500 KB files is a request the server refuses. The byte bound
    is what stops a scan of a repo full of large fixtures from failing."""
    for i in range(6):
        (tmp_path / f"big{i}.txt").write_text("a" * 900_000)
    paths = _secscan.discover(tmp_path)
    for batch in _secscan.batches(tmp_path, paths):
        total = sum(len(f["content"]) for f in batch)
        assert total <= _secscan.BATCH_BYTES or len(batch) == 1
        assert len(batch) <= _secscan.BATCH_FILES


def test_batches_cover_every_readable_file(tmp_path):
    for i in range(25):
        (tmp_path / f"f{i}.py").write_text(f"value = {i}\n" * 3)
    paths = _secscan.discover(tmp_path)
    sent = {f["path"] for b in _secscan.batches(tmp_path, paths) for f in b}
    assert len(sent) == 25


# ── Identity ────────────────────────────────────────────────────────────────

def test_the_device_id_is_stable_across_calls(tmp_path, monkeypatch):
    cfg: dict = {}
    monkeypatch.setattr(_secscan, "read_config", lambda: cfg)
    monkeypatch.setattr(_secscan, "write_config", lambda c: cfg.update(c))
    first = _secscan.device_id()
    assert first.startswith("dev_")
    assert _secscan.device_id() == first


def test_a_token_in_the_remote_url_is_not_put_in_the_report():
    """git remotes often carry a token. It is not going into a report that
    is meant to be shared."""
    dirty = "https://x-access-token:ghp_secretvalue@github.com/org/repo.git"
    clean = _secscan._strip_credentials(dirty)
    assert "ghp_secretvalue" not in clean
    assert clean == "https://github.com/org/repo.git"


def test_project_context_names_the_folder_and_machine(tmp_path, monkeypatch):
    monkeypatch.setattr(_secscan, "read_config", lambda: {"username": "priya"})
    monkeypatch.setattr(_secscan, "device_id", lambda: "dev_test")
    monkeypatch.setattr(_secscan, "_git", lambda *a: "")
    ctx = _secscan.project_context(Path(tmp_path))
    assert ctx["project_name"] == Path(tmp_path).name
    assert ctx["folder_path"] == str(Path(tmp_path).resolve())
    assert ctx["device_id"] == "dev_test"
    assert ctx["username"] == "priya"
    assert ctx["hostname"]
    assert ctx["os"]


def test_it_refuses_a_path_that_is_not_a_folder(tmp_path, capsys):
    f = tmp_path / "a.txt"
    f.write_text("hi")
    assert _secscan.run(str(f)) == 2


def test_it_refuses_when_not_configured(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(_secscan, "read_config", lambda: {})
    assert _secscan.run(str(tmp_path)) == 2
    assert "--configure" in capsys.readouterr().err


def test_the_printed_link_carries_the_device_id():
    """Without it the link 403s on a machine that has never signed in --
    which is the case it exists for."""
    u = _secscan._with_device("https://g.example.com/security-scan/s_1", "dev_x1")
    assert u == "https://g.example.com/security-scan/s_1?d=dev_x1"
    # and it appends, rather than clobbering, an existing query string
    u2 = _secscan._with_device("https://g/x?a=1", "dev_x1")
    assert u2 == "https://g/x?a=1&d=dev_x1"
    assert _secscan._with_device("", "dev_x1") == ""


# ── Documents ───────────────────────────────────────────────────────────────
# Office files, PDFs and images are containers, not text. The agent cannot
# read them -- Tika is Java and cannot be embedded in a pip package -- so it
# uploads the bytes and the server extracts. These tests cover the handover.

@pytest.mark.parametrize("name", [
    "contract.pdf", "Q3.xlsx", "notes.docx", "deck.pptx", "photo.JPEG",
    "scan.tiff", "letter.rtf", "mail.eml",
])
def test_documents_are_recognised(name, tmp_path):
    assert _secscan.is_document(tmp_path / name)


@pytest.mark.parametrize("name", ["main.py", "README.md", "a.yml", "Makefile"])
def test_source_files_are_not_documents(name, tmp_path):
    assert not _secscan.is_document(tmp_path / name)


def test_documents_are_no_longer_skipped_by_name():
    """They used to be: *.pdf and the image suffixes were in SKIP_GLOBS, so
    a folder of contracts scanned clean because nothing in it was read."""
    for rel in ("docs/contract.pdf", "img/receipt.png", "q3.xlsx"):
        assert not _secscan._skip(rel)


def test_binaries_with_no_text_in_them_are_still_skipped():
    for rel in ("app.exe", "lib.so", "bundle.zip", "clip.mp4", "font.woff2"):
        assert _secscan._skip(rel)


def test_a_document_is_uploaded_as_base64(tmp_path):
    raw = b"%PDF-1.7\x00\x01binary\xff"
    (tmp_path / "a.pdf").write_bytes(raw)
    (tmp_path / "b.py").write_text("x = 1\n" * 4)

    sent = list(_secscan.batches(tmp_path, _secscan.discover(tmp_path)))
    flat = [f for batch in sent for f in batch]
    doc = next(f for f in flat if f["path"] == "a.pdf")
    src = next(f for f in flat if f["path"] == "b.py")

    assert doc["encoding"] == "base64"
    assert _b64.b64decode(doc["content"]) == raw
    assert src["encoding"] == "text" and src["content"].startswith("x = 1")


def test_text_and_documents_travel_in_separate_batches(tmp_path):
    for i in range(3):
        (tmp_path / f"f{i}.py").write_text("import os\n" * 20)
        (tmp_path / f"d{i}.pdf").write_bytes(b"%PDF" + b"x" * 500)

    for batch in _secscan.batches(tmp_path, _secscan.discover(tmp_path)):
        kinds = {f["encoding"] for f in batch}
        assert len(kinds) == 1, f"mixed batch: {kinds}"


def test_a_document_batch_is_bounded_by_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(_secscan, "DOC_BATCH_BYTES", 2000)
    for i in range(5):
        (tmp_path / f"d{i}.pdf").write_bytes(b"%PDF" + b"x" * 900)
    batches = list(_secscan.batches(tmp_path, _secscan.discover(tmp_path)))
    assert len(batches) > 1
    for batch in batches:
        raw = sum(len(_b64.b64decode(f["content"])) for f in batch)
        assert raw <= 2000 + 904      # one file may exceed it on its own


def test_every_document_reaches_a_batch_exactly_once(tmp_path):
    names = {f"doc{i}.pdf" for i in range(9)} | {f"src{i}.py" for i in range(9)}
    for n in names:
        if n.endswith(".pdf"):
            (tmp_path / n).write_bytes(b"%PDF" + b"y" * 200)
        else:
            (tmp_path / n).write_text("value = 1\n" * 10)
    seen = [f["path"] for b in _secscan.batches(tmp_path, _secscan.discover(tmp_path))
            for f in b]
    assert sorted(seen) == sorted(names)
    assert len(seen) == len(set(seen))


def test_an_oversize_document_is_never_discovered(tmp_path, monkeypatch):
    monkeypatch.setattr(_secscan, "MAX_DOC_BYTES", 1000)
    (tmp_path / "huge.pdf").write_bytes(b"%PDF" + b"x" * 5000)
    (tmp_path / "small.pdf").write_bytes(b"%PDF" + b"x" * 100)
    found = {p.name for p in _secscan.discover(tmp_path)}
    assert found == {"small.pdf"}


def test_a_large_source_file_is_still_truncated_not_dropped(tmp_path):
    """Source files are read to MAX_FILE_BYTES; only documents get the
    larger ceiling, because a PDF's text is not in its first megabyte."""
    (tmp_path / "big.py").write_text("a = 1\n" * 400_000)
    text = _secscan.read_text(tmp_path / "big.py")
    assert text is not None and len(text) <= _secscan.MAX_FILE_BYTES


def test_read_bytes_refuses_what_it_cannot_send(tmp_path, monkeypatch):
    monkeypatch.setattr(_secscan, "MAX_DOC_BYTES", 50)
    (tmp_path / "x.pdf").write_bytes(b"x" * 500)
    assert _secscan.read_bytes(tmp_path / "x.pdf") is None


# ── a clean verdict must never cover files nobody read ──────────────────────

def _clean_run(capsys, monkeypatch, tmp_path, *, skipped, scanned=2):
    """Run a scan whose batch comes back clean, with `skipped` unread files."""
    from jarvis_guardian.cli import _secscan

    (tmp_path / "a.txt").write_text("nothing here")

    def fake_call(method, path, payload=None, timeout=None):
        if path.endswith("/batch"):
            return {"files": scanned, "skipped": skipped, "findings": 0}
        if path.endswith("/finish"):
            return {"summary": {"total": 0, "by_severity": {}, "by_kind": {}},
                    "report_url": "http://example.test/r"}
        return {"scan_id": "scan_t", "report_url": "http://example.test/r"}

    monkeypatch.setattr(_secscan, "_call", fake_call)
    monkeypatch.setattr(_secscan, "discover",
                        lambda root: [tmp_path / "a.txt"] * (scanned + skipped))
    monkeypatch.setattr(_secscan, "batches",
                        lambda root, paths: iter([[{"path": "a.txt", "content": "x"}]]))
    monkeypatch.setattr(_secscan, "project_context",
                        lambda root: {"device_id": "dev_test",
                                      "project_name": "p",
                                      "folder_path": str(root), "hostname": "h",
                                      "username": "u", "email": "",
                                      "repo_name": "", "repo_branch": ""})
    monkeypatch.setattr(_secscan, "read_config",
                        lambda: {"server_url": "http://example.test",
                                 "api_key": "k"})
    _secscan.run(str(tmp_path))
    return capsys.readouterr().out


def test_the_clean_message_names_files_that_could_not_be_read(
        capsys, monkeypatch, tmp_path):
    """Found end to end: a folder of documents reported "No secrets or
    sensitive data found in 2 file(s)" while two more had failed to extract
    and were never scanned at all. A clean verdict over files nobody read is
    the one line this tool must never print on its own."""
    out = _clean_run(capsys, monkeypatch, tmp_path, skipped=2)
    assert "No secrets or sensitive data found" in out
    assert "2 file(s) could not be read" in out
    assert "NOT scanned" in out


def test_a_fully_read_clean_scan_says_nothing_extra(capsys, monkeypatch, tmp_path):
    out = _clean_run(capsys, monkeypatch, tmp_path, skipped=0)
    assert "No secrets or sensitive data found" in out
    assert "could not be read" not in out


def test_a_scan_that_examined_nothing_does_not_get_a_tick(
        capsys, monkeypatch, tmp_path):
    """Zero findings over zero readable files is not a clean result, and a
    tick in front of it reads as one."""
    out = _clean_run(capsys, monkeypatch, tmp_path, skipped=3, scanned=0)
    assert "✓" not in out.split("Report:")[0]
    assert "Nothing was scanned" in out
    assert "not a clean result" in out


# ── turning the gateway off must not depend on the key still matching ───────

def test_a_stale_gateway_url_is_still_recognised_as_ours(monkeypatch):
    """--disable-gateway compared ANTHROPIC_BASE_URL against a URL built
    from the CURRENT api_key, so after any re-login it refused to remove
    the stale pointer -- leaving the gateway impossible to switch off in
    precisely the state where it is already broken."""
    from jarvis_guardian.cli import _server

    monkeypatch.setattr(_server, "read_config",
                        lambda: {"server_url": "http://guardian.test",
                                 "api_key": "jgk_NEW"})
    assert _server.gateway_url() == "http://guardian.test/api/v1/gateway/claude/jgk_NEW"
    assert _server.is_jarvis_gateway("http://guardian.test/api/v1/gateway/claude/jgk_OLD")
    assert _server.is_jarvis_gateway(_server.gateway_url())


def test_someone_elses_base_url_is_left_alone():
    from jarvis_guardian.cli import _server

    assert not _server.is_jarvis_gateway("https://api.anthropic.com")
    assert not _server.is_jarvis_gateway("https://corp-proxy.internal/v1")
    assert not _server.is_jarvis_gateway("")
