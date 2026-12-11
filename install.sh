#!/bin/bash
# SpotDiff installer.
#   venv  -> ~/Library/Application Support/SpotDiff/venv
#   app   -> ~/Applications/SpotDiff.app
#   CLI   -> ~/.local/bin/spotdiff
# Runs offline after the one-time package download. Re-run to update.
set -euo pipefail
HERE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SUPPORT="$HOME/Library/Application Support/SpotDiff"
APP="$HOME/Applications/SpotDiff.app"

pick_python() {
  for p in /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
    if [ -x "$p" ] && "$p" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then
      echo "$p"; return 0
    fi
  done
  return 1
}

PY="$(pick_python)" || { echo "SpotDiff needs Python 3.9 or later. Run: xcode-select --install"; exit 1; }
echo "• Python: $("$PY" --version 2>&1) ($PY)"

mkdir -p "$SUPPORT"
"$PY" -m venv --clear "$SUPPORT/venv"
"$SUPPORT/venv/bin/python" -m pip install --quiet --disable-pip-version-check --upgrade pip
echo "• Installing packages (wheels only)"
"$SUPPORT/venv/bin/python" -m pip install --quiet --disable-pip-version-check \
  --only-binary=:all: --no-binary=proxy_tools -r "$HERE/requirements.txt"

echo "• Building $APP"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp -R "$HERE/spotdiff" "$APP/Contents/Resources/spotdiff"
find "$APP/Contents/Resources" -name "__pycache__" -type d -prune -exec rm -rf {} +
cp "$HERE/spotdiff/assets/SpotDiff.icns" "$APP/Contents/Resources/SpotDiff.icns"
cat > "$APP/Contents/Info.plist" <<'PLIST'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>SpotDiff</string>
  <key>CFBundleDisplayName</key><string>SpotDiff</string>
  <key>CFBundleIdentifier</key><string>com.mixedbybrendan.spotdiff</string>
  <key>CFBundleVersion</key><string>1.3.1</string>
  <key>CFBundleShortVersionString</key><string>1.3.1</string>
  <key>CFBundleExecutable</key><string>SpotDiff</string>
  <key>CFBundleIconFile</key><string>SpotDiff</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
PLIST
cat > "$APP/Contents/MacOS/SpotDiff" <<'LAUNCH'
#!/bin/bash
RES="$(cd "$(dirname "$0")/../Resources" && pwd)"
export PYTHONPATH="$RES"
exec "$HOME/Library/Application Support/SpotDiff/venv/bin/python" -m spotdiff.app "$@"
LAUNCH
chmod +x "$APP/Contents/MacOS/SpotDiff"
touch "$APP"
# refresh the Finder/Dock icon cache for the new icon
/System/Library/Frameworks/CoreServices.framework/Frameworks/LaunchServices.framework/Support/lsregister -f "$APP" >/dev/null 2>&1 || true

mkdir -p "$HOME/.local/bin"
cat > "$HOME/.local/bin/spotdiff" <<CLI
#!/bin/bash
export PYTHONPATH="$APP/Contents/Resources"
exec "$SUPPORT/venv/bin/python" -m spotdiff "\$@"
CLI
chmod +x "$HOME/.local/bin/spotdiff"

echo "• Checking"
PYTHONPATH="$APP/Contents/Resources" "$SUPPORT/venv/bin/python" -c "import spotdiff.app, spotdiff.ptsl, webview, grpc; print('  ok')"
echo
echo "Installed. Open it with:  open \"$APP\""
case ":$PATH:" in *":$HOME/.local/bin:"*) ;; *) echo "For the CLI, add ~/.local/bin to your PATH:  echo 'export PATH=\"\$HOME/.local/bin:\$PATH\"' >> ~/.zshrc";; esac
