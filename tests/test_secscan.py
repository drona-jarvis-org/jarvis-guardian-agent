"""The agent's --security-scan: what it walks, and what it reports itself as."""
from pathlib import Path

import pytest

from jarvis_guardian.cli import _secscan

AWS_ID = "AKIA" + "1234567890ABCDEF"


@pytest.mark.parametrize("rel", [
    "node_modules/pkg/index.js", ".git/config", "dist/app.min.js",
    "yarn.lock", "img/logo.png", "x/__pycache__/y.pyc", ".venv/lib/s.py",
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
