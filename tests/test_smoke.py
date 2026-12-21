"""Smoke tests.

The agent has no unit suite yet -- its logic lives in hooks that talk to a
server and draw dialogs. These cover the things that, if broken, make every
hook fail at once with no obvious symptom: the package will not import, the
entry point will not start, or the version is reported inconsistently again.

A richer suite that exercises the decision path against a stub server is a
very welcome contribution -- see CONTRIBUTING.md.
"""
from __future__ import annotations

import subprocess
import sys

import jarvis_guardian


def test_package_version_is_a_release_number():
    parts = jarvis_guardian.__version__.split(".")
    assert len(parts) == 3, jarvis_guardian.__version__
    assert all(p.isdigit() for p in parts), jarvis_guardian.__version__


def test_cli_reports_the_package_version():
    """These were three separate literals once, and `pip show` and --version
    disagreed about what was installed."""
    from jarvis_guardian.cli.main import __version__ as cli_version
    assert cli_version == jarvis_guardian.__version__


def test_setup_py_declares_the_package_version():
    import pathlib
    import re
    root = pathlib.Path(__file__).resolve().parents[1]
    setup = (root / "setup.py").read_text(encoding="utf-8")
    assert "version=version" in setup, "setup.py should read the package version, not restate it"
    init = (root / "jarvis_guardian" / "__init__.py").read_text(encoding="utf-8")
    assert re.search(r'__version__\s*=\s*"[^"]+"', init)


def test_setup_py_reads_files_with_an_explicit_encoding():
    """setup.py runs under the user's locale encoding, which is cp1252 on
    Windows. The README carries non-ASCII, so a bare read_text() made
    `pip install` fail on Windows with a UnicodeDecodeError."""
    import pathlib
    setup = (pathlib.Path(__file__).resolve().parents[1] / "setup.py").read_text(encoding="utf-8")
    assert ".read_text()" not in setup, "read_text() without an encoding breaks on Windows"


def test_every_hook_module_imports():
    """A hook that cannot be imported fails for every event in every IDE."""
    import importlib
    for mod in ("claude_hook", "cursor_hook", "codex_hook", "guard", "main"):
        importlib.import_module(f"jarvis_guardian.cli.{mod}")


def test_entry_point_starts():
    out = subprocess.run([sys.executable, "-m", "jarvis_guardian", "--version"],
                         capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert jarvis_guardian.__version__ in out.stdout
