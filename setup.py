import re

from pathlib import Path
from setuptools import setup, find_packages

HERE = Path(__file__).parent
readme = HERE / "README.md"
long_description = readme.read_text() if readme.exists() else ""

# Read the version rather than import it: setup.py runs before the package's
# dependencies exist, so importing jarvis_guardian here would fail on a clean
# build machine.
version = re.search(r'__version__\s*=\s*"([^"]+)"',
                    (HERE / "jarvis_guardian" / "__init__.py").read_text()).group(1)

setup(
    name="jarvis-guardian",
    version=version,
    author="Jarvis Guardian Team",
    description="IDE security layer for Cursor, Claude Code, and Codex CLI — intent guard, prompt sensitivity, and prompt optimization",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/drona-jarvis-org/jarvis-guardian-agent",
    packages=find_packages(exclude=["tests", "test"]),
    python_requires=">=3.9",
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
