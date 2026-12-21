from setuptools import setup, find_packages
from pathlib import Path

readme = (Path(__file__).parent / "README.md")
long_description = readme.read_text() if readme.exists() else ""

setup(
    name="jarvis-guardian",
    version="1.0.0",
    author="Jarvis Guardian Team",
    description="IDE security layer for Cursor, Claude Code, and Codex CLI — intent guard, prompt sensitivity, and prompt optimization",
    long_description=long_description,
    long_description_content_type="text/markdown",
    url="https://github.com/drona-jarvis-org/jarvis_guardian",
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
