#!/bin/bash
# Build script for Jarvis Guardian CLI binary
# Creates a standalone binary using PyInstaller for macOS

set -e

echo "🔨 Building Jarvis Guardian CLI binary..."

ARCH=$(uname -m)
echo "📦 Building for architecture: $ARCH"

if [[ "$OSTYPE" != "darwin"* ]]; then
    echo "❌ Error: This build script is for macOS only"
    exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
CLI_MAIN="$PROJECT_ROOT/jarvis_guardian/cli/main.py"

mkdir -p "$PROJECT_ROOT/bin"

echo "📥 Checking PyInstaller..."
if ! python3 -m PyInstaller --version > /dev/null 2>&1; then
    echo "📥 Installing PyInstaller..."
    python3 -m pip install --user --upgrade pyinstaller \
        || python3 -m pip install --break-system-packages --upgrade pyinstaller
fi

echo "🧹 Cleaning previous builds..."
rm -rf "$PROJECT_ROOT/build" "$PROJECT_ROOT/dist" "$PROJECT_ROOT"/*.spec
rm -f "$PROJECT_ROOT/bin/jarvis-guardian"

if [ ! -f "$CLI_MAIN" ]; then
    echo "❌ Error: jarvis_guardian/cli/main.py not found at $CLI_MAIN"
    exit 1
fi

# ---------------------------------------------------------------------------
# Ensure runtime dependencies are importable by the BUILD Python so that
# PyInstaller's --collect-all can actually find and bundle them.
# ---------------------------------------------------------------------------
echo "📦 Ensuring build-time dependencies are available to PyInstaller..."
BUILD_DEPS="requests urllib3 certifi charset-normalizer idna psutil"
for dep in $BUILD_DEPS; do
    python3 -c "import ${dep//-/_}" 2>/dev/null && continue
    echo "   Installing $dep for build..."
    python3 -m pip install --user "$dep" -q 2>/dev/null \
        || python3 -m pip install --break-system-packages "$dep" -q 2>/dev/null \
        || echo "   ⚠️  Could not install $dep — binary may lack it at runtime"
done

# ---------------------------------------------------------------------------
# copy_metadata_if_exists PYTHON PKG ...
#
# Emits '--copy-metadata PKG' only when the interpreter can find the package's
# metadata — silently skipping packages without dist-info (Homebrew Python).
# ---------------------------------------------------------------------------
copy_metadata_if_exists() {
    local py="$1"; shift
    for pkg in "$@"; do
        if "$py" -c \
            "import importlib.metadata; importlib.metadata.distribution('$pkg')" \
            2>/dev/null; then
            printf -- '--copy-metadata %s ' "$pkg"
        fi
    done
}

# ---------------------------------------------------------------------------
# tray_flags PYTHON
#
# Emit --collect-all flags for the tray widget deps (pystray + Pillow, plus the
# pyobjc frameworks pystray needs on macOS) ONLY when they're importable by the
# build interpreter. If they're missing the tray simply isn't bundled and
# `--tray` degrades to a friendly "use --login" message — the build still works.
# ---------------------------------------------------------------------------
tray_flags() {
    local py="$1"
    "$py" -c "import pystray, PIL" 2>/dev/null || { echo ""; return; }
    printf -- '--collect-all pystray --collect-all PIL '
    if [[ "$(uname -s)" == "Darwin" ]]; then
        for fw in objc Foundation AppKit Quartz PyObjCTools; do
            "$py" -c "import $fw" 2>/dev/null && printf -- '--collect-all %s ' "$fw"
        done
    fi
}

# ---------------------------------------------------------------------------
# Build with PyInstaller
# ---------------------------------------------------------------------------
echo "🔨 Building binary with PyInstaller..."
cd "$PROJECT_ROOT"

PY=$(python3 -c "import sys; print(sys.executable)")

# shellcheck disable=SC2046
python3 -m PyInstaller \
    --name jarvis-guardian \
    --onefile \
    --console \
    --clean \
    --noconfirm \
    \
    --hidden-import jarvis_guardian \
    --hidden-import jarvis_guardian.__main__ \
    --hidden-import jarvis_guardian.cli \
    --hidden-import jarvis_guardian.cli.main \
    --hidden-import jarvis_guardian.cli.cursor_hook \
    --hidden-import jarvis_guardian.cli.claude_hook \
    --hidden-import jarvis_guardian.cli.codex_hook \
    --hidden-import jarvis_guardian.cli._tray \
    --hidden-import jarvis_guardian.cli._pii \
    --hidden-import jarvis_guardian.cli._urlguard \
    --hidden-import jarvis_guardian.core \
    --hidden-import jarvis_guardian.core.intent_guard \
    --hidden-import jarvis_guardian.core.intent_policy \
    \
    --collect-all jarvis_guardian \
    --collect-all psutil \
    --collect-all requests \
    --collect-all urllib3 \
    $(tray_flags "$PY") \
    \
    $(copy_metadata_if_exists "$PY" psutil requests urllib3 jarvis-guardian) \
    \
    --hidden-import asyncio \
    --hidden-import asyncio.events \
    --hidden-import asyncio.base_events \
    --hidden-import asyncio.tasks \
    --hidden-import asyncio.futures \
    --hidden-import ssl \
    --hidden-import _ssl \
    --hidden-import http \
    --hidden-import http.client \
    --hidden-import urllib.request \
    --hidden-import urllib.parse \
    --hidden-import urllib.error \
    --hidden-import socket \
    --hidden-import select \
    --hidden-import selectors \
    --hidden-import concurrent.futures \
    --hidden-import concurrent.futures.thread \
    --hidden-import multiprocessing \
    --hidden-import ctypes \
    --hidden-import ctypes.util \
    --hidden-import importlib.metadata \
    --hidden-import importlib.resources \
    --hidden-import importlib.util \
    --hidden-import collections.abc \
    --hidden-import queue \
    --hidden-import threading \
    --hidden-import subprocess \
    --hidden-import signal \
    --hidden-import hashlib \
    --hidden-import struct \
    --hidden-import math \
    --hidden-import functools \
    --hidden-import dataclasses \
    --hidden-import enum \
    --hidden-import pathlib \
    --hidden-import datetime \
    --hidden-import re \
    --hidden-import json \
    --hidden-import base64 \
    --hidden-import platform \
    --hidden-import configparser \
    --hidden-import logging \
    --hidden-import logging.handlers \
    --hidden-import warnings \
    --hidden-import weakref \
    --hidden-import abc \
    --hidden-import io \
    --hidden-import textwrap \
    --hidden-import shutil \
    --hidden-import tempfile \
    --hidden-import copy \
    --hidden-import traceback \
    --hidden-import inspect \
    --hidden-import getpass \
    --hidden-import locale \
    --hidden-import codecs \
    --hidden-import encodings \
    --hidden-import encodings.utf_8 \
    --hidden-import encodings.ascii \
    --hidden-import encodings.latin_1 \
    \
    --paths . \
    "jarvis_guardian/cli/main.py"

echo "📦 Copying binary to bin/jarvis-guardian..."
cp "$PROJECT_ROOT/dist/jarvis-guardian" "$PROJECT_ROOT/bin/jarvis-guardian"
chmod +x "$PROJECT_ROOT/bin/jarvis-guardian"

# Ad-hoc sign immediately so the kernel doesn't do a slow XProtect rescan on first exec
if [[ "$(uname -s)" == "Darwin" ]]; then
    xattr -c "$PROJECT_ROOT/bin/jarvis-guardian" 2>/dev/null || true
    codesign --sign - --force "$PROJECT_ROOT/bin/jarvis-guardian" 2>/dev/null \
        && echo "✅ Ad-hoc signed" || echo "⚠️  codesign not available — first run may be slow"
fi

if [ -f "$PROJECT_ROOT/bin/jarvis-guardian" ]; then
    echo "✅ Build successful!"
    echo "📦 Binary location: $PROJECT_ROOT/bin/jarvis-guardian"
    echo "📏 Binary size: $(du -h "$PROJECT_ROOT/bin/jarvis-guardian" | cut -f1)"
    echo "🏗️  Architecture: $ARCH"

    echo ""
    echo "🧹 Cleaning up build artifacts..."
    rm -rf "$PROJECT_ROOT/build" "$PROJECT_ROOT/dist" "$PROJECT_ROOT/dist-arch" "$PROJECT_ROOT"/*.spec
    echo "✅ Cleaned up"
else
    echo "❌ Build failed — binary not found"
    exit 1
fi

echo ""
echo "🎉 Done! Binary is ready at: $PROJECT_ROOT/bin/jarvis-guardian"
echo ""
echo "💡 To build for both architectures (universal binary):"
echo "   bash scripts/build-universal.sh"
echo ""
echo "💡 To install:"
echo "   bash scripts/install_jarvis_guardian.sh"
