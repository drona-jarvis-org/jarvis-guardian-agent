import re
from pathlib import Path

from setuptools import find_packages, setup

HERE = Path(__file__).parent
readme = HERE / "README.md"
# encoding is explicit on every read here. Without it Python uses the locale
# encoding, which is cp1252 on Windows, and this README has 106 non-ASCII
# characters -- so `pip install` died with a UnicodeDecodeError on one of the
# three platforms the agent installs hooks for.
long_description = readme.read_text(encoding="utf-8") if readme.exists() else ""

# Read the version rather than import it: setup.py runs before the package's
# dependencies exist, so importing jarvis_guardian here would fail on a clean
# build machine.
version = re.search(r'__version__\s*=\s*"([^"]+)"',
                    (HERE / "jarvis_guardian" / "__init__.py")
                    .read_text(encoding="utf-8")).group(1)

setup(
    name="jarvis-guardian",
    version=version,
    author="Jarvis Guardian Team",
    description="IDE security layer for Cursor, Claude Code, and Codex CLI — intent guard, prompt sensitivity, and prompt optimization",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/drona-jarvis-org/jarvis-guardian-agent",
    packages=find_packages(exclude=["tests", "test"]),
    # 3.10, not 3.9: 3.9 reached end of life in October 2025 and is no longer
    # on the CI runners, and a floor that is never tested is a guess.
    python_requires=">=3.10",
    install_requires=["requests>=2.31.0", "psutil>=5.9.6"],
    entry_points={
        "console_scripts": [
            "jarvis-guardian=jarvis_guardian.cli.main:main",
        ],
    },
    classifiers=[
        "Development Status :: 4 - Beta",
        "Intended Audience :: Developers",
        "Topic :: Security",
        "License :: OSI Approved :: MIT License",
        "Programming Language :: Python :: 3",
        "Operating System :: MacOS",
    ],
    include_package_data=True,
    zip_safe=False,
)
