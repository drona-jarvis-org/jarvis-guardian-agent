#!/bin/bash
# =============================================================================
# Jarvis Guardian — macOS .pkg installer builder  (run on macOS)
# =============================================================================
# Builds a double-click GUI installer (JarvisGuardian.pkg) that bundles the
# client binary, and on install: bakes the server URL, wires the IDE hooks,
# installs the tray, and opens the browser to sign in — all as the logged-in
# user. Optionally uploads it to the server as the macOS "installer" artifact.
#
# Usage (from the repo root):
#   bash scripts/build_macos_pkg.sh --server http://localhost:7534 \
#        [--binary bin/jarvis-guardian] [--version 2.0.0] \
#        [--sign "Developer ID Installer: Your Co (TEAMID)"] \
#        [--upload-key jgk_ADMIN_KEY]
#
# Unsigned pkgs trigger Gatekeeper ("unidentified developer" → right-click ▸
# Open). Pass --sign with an Apple Developer ID Installer identity to make it
# seamless.
# =============================================================================
set -euo pipefail

SERVER=""; BINARY="bin/jarvis-guardian"; VERSION="2.0.0"; SIGN=""; UPLOAD_KEY=""
while [ $# -gt 0 ]; do
  case "$1" in
    --server) SERVER="$2"; shift 2;;
    --binary) BINARY="$2"; shift 2;;
    --version) VERSION="$2"; shift 2;;
    --sign) SIGN="$2"; shift 2;;
    --upload-key) UPLOAD_KEY="$2"; shift 2;;
    *) echo "unknown arg: $1"; exit 1;;
  esac
done
[ -n "$SERVER" ] || { echo "ERROR: --server is required (the Jarvis Server URL to bake in)"; exit 1; }
[ -f "$BINARY" ] || { echo "ERROR: binary not found at $BINARY (run scripts/build.sh first)"; exit 1; }

WORK="$(mktemp -d)"; ROOT="$WORK/root"; SCRIPTS="$WORK/scripts"
mkdir -p "$ROOT/usr/local/bin" "$SCRIPTS"
cp "$BINARY" "$ROOT/usr/local/bin/jarvis-guardian"
chmod 755 "$ROOT/usr/local/bin/jarvis-guardian"

# postinstall — runs as root; performs per-user setup as the console user.
cat > "$SCRIPTS/postinstall" <<POSTEOF
#!/bin/bash
SERVER_URL="$SERVER"
BIN="/usr/local/bin/jarvis-guardian"
chmod +x "\$BIN" 2>/dev/null || true
CU="\$(stat -f%Su /dev/console 2>/dev/null)"
[ -z "\$CU" ] && CU="\${USER:-root}"
UID_="\$(id -u "\$CU" 2>/dev/null)"
asuser() { launchctl asuser "\$UID_" sudo -u "\$CU" -H "\$@"; }
asuser "\$BIN" --set-server "\$SERVER_URL" || true
asuser "\$BIN" --guard || true
asuser "\$BIN" --install-tray || true
# open the browser sign-in in the background so the installer finishes promptly
asuser "\$BIN" --login >/dev/null 2>&1 &
exit 0
POSTEOF
chmod 755 "$SCRIPTS/postinstall"

OUT="$(cd "$(dirname "$BINARY")/.." && pwd)/dist"
mkdir -p "$OUT"
PKG="$OUT/JarvisGuardian.pkg"
echo "Building $PKG (server baked: $SERVER)"

if [ -n "$SIGN" ]; then
  pkgbuild --root "$ROOT" --scripts "$SCRIPTS" --identifier io.jarvisguardian.agent \
    --version "$VERSION" --install-location / --sign "$SIGN" "$PKG"
else
  pkgbuild --root "$ROOT" --scripts "$SCRIPTS" --identifier io.jarvisguardian.agent \
    --version "$VERSION" --install-location / "$PKG"
fi

rm -rf "$WORK"
echo "✓ Built $PKG"
[ -z "$SIGN" ] && echo "  (unsigned — Gatekeeper will need right-click ▸ Open, or pass --sign)"

if [ -n "$UPLOAD_KEY" ]; then
  echo "Uploading as macOS installer to $SERVER ..."
  curl -s -X POST "$SERVER/api/v1/install/upload" \
    -H "X-API-Key: $UPLOAD_KEY" \
    -F "os=macos" -F "kind=installer" -F "version=$VERSION" \
    -F "file=@$PKG;filename=JarvisGuardian.pkg" && echo "" && echo "✓ Uploaded — see $SERVER/download"
fi
