#!/bin/bash
set -euo pipefail

export PATH="$HOME/.cargo/bin:$PATH"
cd /Users/yatharthnehva/RecruiterAPP

# Optional: set your Developer ID Application identity here for signed builds
# export APPLE_SIGNING_IDENTITY="Developer ID Application: Your Name (TEAMID)"

echo "1. Building Python sidecar with PyInstaller..."
.venv/bin/pyinstaller \
  --onefile \
  --name notice-board-server \
  --add-data "ui:ui" \
  --noconfirm \
  server.py

TARGET_TRIPLE="$(rustc -vV | awk '/^host:/{print $2}')"
mkdir -p src-tauri/binaries
cp dist/notice-board-server "src-tauri/binaries/notice-board-server-${TARGET_TRIPLE}"
chmod +x "src-tauri/binaries/notice-board-server-${TARGET_TRIPLE}"

echo "2. Building Tauri macOS .app and .dmg..."
cargo tauri build

echo "Done. Outputs under src-tauri/target/release/bundle/"
