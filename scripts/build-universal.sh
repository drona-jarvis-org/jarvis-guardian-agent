#!/bin/bash
# Build universal binary for Jarvis Guardian CLI
# Creates a universal binary supporting both x86_64 and arm64 architectures

set -e

echo "🔨 Building Universal Jarvis Guardian CLI binary..."
echo "📦 This will create a binary that works on both Intel and Apple Silicon Macs"
echo ""

if [[ "$OSTYPE" != "darwin"* ]]; then
    echo "❌ Error: This build script is for macOS only"
    exit 1
fi

CURRENT_ARCH=$(uname -m)
echo "🖥️  Current architecture: $CURRENT_ARCH"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
CLI_MAIN="$PROJECT_ROOT/jarvis_guardian/cli/main.py"

mkdir -p "$PROJECT_ROOT/bin"
mkdir -p "$PROJECT_ROOT/dist-arch"

if [ ! -f "$CLI_MAIN" ]; then
    echo "❌ Error: jarvis_guardian/cli/main.py not found at $CLI_MAIN"
    exit 1
fi

echo "📥 Checking PyInstaller..."
if ! python3 -m PyInstaller --version > /dev/null 2>&1; then
    echo "📥 Installing PyInstaller..."
    python3 -m pip install --user pyinstaller 2>/dev/null \
        || python3 -m pip install --break-system-packages pyinstaller 2>/dev/null \
        || { echo "❌ Could not install PyInstaller. Run: pip3 install pyinstaller"; exit 1; }
fi

# ---------------------------------------------------------------------------
# copy_metadata_if_exists PYTHON PKG ...
# ---------------------------------------------------------------------------
copy_metadata_if_exists() {
    local py="$1"; shift
    for pkg in "$@"; do
        if "$py" -c "import importlib.metadata; importlib.metadata.distribution('$pkg')" 2>/dev/null; then
            printf -- '--copy-metadata %s ' "$pkg"
        fi
    done
}

# ---------------------------------------------------------------------------
# Shared PyInstaller args — called once per architecture.
# ---------------------------------------------------------------------------
_pyinstaller_args() {
    local py="$1"
    echo \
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
        --hidden-import jarvis_guardian.core \
        --hidden-import jarvis_guardian.core.intent_guard \
        --hidden-import jarvis_guardian.core.intent_policy \
        \
        --collect-all jarvis_guardian \
        --collect-all psutil \
        --collect-all requests \
        --collect-all urllib3 \
        \
        $(copy_metadata_if_exists "$py" psutil requests urllib3) \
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
        --paths .
}

# ---------------------------------------------------------------------------
# Build for a specific architecture
# ---------------------------------------------------------------------------
build_for_arch() {
    local arch=$1
    echo ""
    echo "🔨 Building for $arch..."

    rm -rf "$PROJECT_ROOT/build" "$PROJECT_ROOT/dist" "$PROJECT_ROOT"/*.spec

    local arch_py3
    arch_py3=$(arch -$arch python3 -c "import sys; print(sys.executable)" 2>/dev/null || echo "")
    if [ -n "$arch_py3" ]; then
        for dep in requests urllib3 certifi charset_normalizer idna psutil; do
            arch -$arch "$arch_py3" -c "import $dep" 2>/dev/null && continue
            echo "   Installing $dep for $arch build..."
            arch -$arch "$arch_py3" -m pip install --user "${dep//_/-}" -q 2>/dev/null \
                || arch -$arch "$arch_py3" -m pip install --break-system-packages "${dep//_/-}" -q 2>/dev/null \
                || echo "   ⚠️  Could not install $dep — binary may lack it for $arch"
        done
    fi

    cd "$PROJECT_ROOT"

    if ! arch -$arch python3 -m PyInstaller --version > /dev/null 2>&1; then
        echo "❌ PyInstaller not available for $arch."
        return 1
    fi

    local arch_py
    arch_py=$(arch -$arch python3 -c "import sys; print(sys.executable)")

    # shellcheck disable=SC2046
    arch -$arch python3 -m PyInstaller \
        $(_pyinstaller_args "$arch_py") \
        "jarvis_guardian/cli/main.py" \
        2>&1 | tee "$PROJECT_ROOT/.build-$$.log" \
               | grep -E "(INFO|ERROR|WARNING|Building|Traceback|ModuleNotFoundError|No module)" \
        || true

    if [ -f "$PROJECT_ROOT/dist/jarvis-guardian" ]; then
        rm -f "$PROJECT_ROOT/.build-$$.log"
        cp "$PROJECT_ROOT/dist/jarvis-guardian" "$PROJECT_ROOT/dist-arch/jarvis-guardian-$arch"
        echo "✅ Built successfully for $arch"
    else
        echo "❌ Build failed for $arch"
        echo "📋 Last 30 lines of build output:"
        tail -30 "$PROJECT_ROOT/.build-$$.log" 2>/dev/null || true
        rm -f "$PROJECT_ROOT/.build-$$.log"
        return 1
    fi
}

# ---------------------------------------------------------------------------
# Main build logic
# ---------------------------------------------------------------------------
if [[ "$CURRENT_ARCH" == "arm64" ]]; then
    echo "✅ Running on Apple Silicon — can build for both architectures"

    build_for_arch arm64

    echo ""
    echo "🔨 Building for x86_64 using Rosetta..."
    if arch -x86_64 python3 --version > /dev/null 2>&1; then
        build_for_arch x86_64
    else
        echo "⚠️  Cannot build for x86_64 — Rosetta or x86_64 Python not available"
        echo "📦 Creating arm64-only binary..."
        cp "$PROJECT_ROOT/dist-arch/jarvis-guardian-arm64" "$PROJECT_ROOT/bin/jarvis-guardian"
        chmod +x "$PROJECT_ROOT/bin/jarvis-guardian"
        echo "✅ Binary created at $PROJECT_ROOT/bin/jarvis-guardian (arm64 only)"

        echo ""
        echo "🧹 Cleaning up build artifacts..."
        rm -rf "$PROJECT_ROOT/build" "$PROJECT_ROOT/dist" "$PROJECT_ROOT/dist-arch" "$PROJECT_ROOT"/*.spec
        exit 0
    fi

    if [ -f "$PROJECT_ROOT/dist-arch/jarvis-guardian-arm64" ] && [ -f "$PROJECT_ROOT/dist-arch/jarvis-guardian-x86_64" ]; then
        echo ""
        echo "🔗 Creating universal binary with lipo..."
        lipo -create \
            "$PROJECT_ROOT/dist-arch/jarvis-guardian-arm64" \
            "$PROJECT_ROOT/dist-arch/jarvis-guardian-x86_64" \
            -output "$PROJECT_ROOT/bin/jarvis-guardian"
        chmod +x "$PROJECT_ROOT/bin/jarvis-guardian"

        echo "✅ Universal binary created!"
        echo "📦 Binary location: $PROJECT_ROOT/bin/jarvis-guardian"
        echo "📏 Binary size: $(du -h "$PROJECT_ROOT/bin/jarvis-guardian" | cut -f1)"
        echo ""
        echo "🏗️  Architectures in binary:"
        lipo -info "$PROJECT_ROOT/bin/jarvis-guardian"

        echo ""
        echo "🧪 Testing binary..."
        "$PROJECT_ROOT/bin/jarvis-guardian" --version > /dev/null 2>&1 \
            && echo "✅ Binary works correctly!" \
            || echo "⚠️  Binary may have issues — run: $PROJECT_ROOT/bin/jarvis-guardian --version"

        echo ""
        echo "🧹 Cleaning up build artifacts..."
        rm -rf "$PROJECT_ROOT/build" "$PROJECT_ROOT/dist" "$PROJECT_ROOT/dist-arch" "$PROJECT_ROOT"/*.spec
    else
        echo "❌ Failed to create universal binary — missing architecture builds"
        exit 1
    fi

elif [[ "$CURRENT_ARCH" == "x86_64" ]]; then
    echo "⚠️  Running on Intel Mac — building x86_64 only"
    build_for_arch x86_64
    cp "$PROJECT_ROOT/dist-arch/jarvis-guardian-x86_64" "$PROJECT_ROOT/bin/jarvis-guardian"
    chmod +x "$PROJECT_ROOT/bin/jarvis-guardian"
    echo "✅ Binary created at $PROJECT_ROOT/bin/jarvis-guardian (x86_64 only)"

    echo ""
    echo "🧹 Cleaning up build artifacts..."
    rm -rf "$PROJECT_ROOT/build" "$PROJECT_ROOT/dist" "$PROJECT_ROOT/dist-arch" "$PROJECT_ROOT"/*.spec
else
    echo "❌ Unknown architecture: $CURRENT_ARCH"
    exit 1
fi

echo ""
echo "🎉 Done! Binary is ready at: $PROJECT_ROOT/bin/jarvis-guardian"
