#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PKG_DIR="$ROOT_DIR/JiaoduanMenu"
BUILD_DIR="$ROOT_DIR/build"
APP_BUNDLE="$BUILD_DIR/JiaoduanMenu.app"
BIN_NAME="JiaoduanMenu"

OPEN_AFTER=1
ARCH_FLAGS=()
for arg in "$@"; do
  case "$arg" in
    --no-open) OPEN_AFTER=0 ;;
    # Release builds run on Apple silicon runners; this keeps Intel Macs working too.
    --universal) ARCH_FLAGS=(--arch arm64 --arch x86_64) ;;
    *) echo "usage: $0 [--no-open] [--universal]" >&2; exit 2 ;;
  esac
done

VERSION="$(sed -n 's/^version = "\(.*\)"$/\1/p' "$ROOT_DIR/../pyproject.toml" | head -n 1)"
if [[ -z "$VERSION" ]]; then
  echo "could not read the version from pyproject.toml" >&2
  exit 1
fi

echo "Building JiaoduanMenu $VERSION (release)..."
swift build -c release --package-path "$PKG_DIR" ${ARCH_FLAGS[@]+"${ARCH_FLAGS[@]}"}
BIN_PATH="$(swift build -c release --package-path "$PKG_DIR" ${ARCH_FLAGS[@]+"${ARCH_FLAGS[@]}"} --show-bin-path)/$BIN_NAME"

rm -rf "$APP_BUNDLE"
mkdir -p "$APP_BUNDLE/Contents/MacOS" "$APP_BUNDLE/Contents/Resources"
cp "$BIN_PATH" "$APP_BUNDLE/Contents/MacOS/$BIN_NAME"
chmod +x "$APP_BUNDLE/Contents/MacOS/$BIN_NAME"

cat > "$APP_BUNDLE/Contents/Info.plist" <<PLIST
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
    <key>CFBundleDevelopmentRegion</key>
    <string>en</string>
    <key>CFBundleExecutable</key>
    <string>JiaoduanMenu</string>
    <key>CFBundleIdentifier</key>
    <string>dev.jiaoduan.menu</string>
    <key>CFBundleInfoDictionaryVersion</key>
    <string>6.0</string>
    <key>CFBundleName</key>
    <string>JiaoduanMenu</string>
    <key>CFBundlePackageType</key>
    <string>APPL</string>
    <key>CFBundleShortVersionString</key>
    <string>$VERSION</string>
    <key>CFBundleVersion</key>
    <string>1</string>
    <key>LSMinimumSystemVersion</key>
    <string>14.0</string>
    <key>LSUIElement</key>
    <true/>
    <key>NSFaceIDUsageDescription</key>
    <string>Verify your identity before approving an AI browser Commit Gate.</string>
</dict>
</plist>
PLIST

codesign --force --deep --sign - "$APP_BUNDLE" >/dev/null 2>&1 || true
echo "Built app bundle: $APP_BUNDLE"

if [[ "$OPEN_AFTER" -eq 1 ]]; then
  open "$APP_BUNDLE"
fi
