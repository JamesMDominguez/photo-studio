#!/bin/zsh
# Builds "Photo Studio.app" next to the Photo Editor folder (no Xcode needed:
# the Command Line Tools' swiftc is enough).
#   desktop/build.sh
# The app runs the code in ../Photo Editor (see PhotoStudio.swift), so it
# stays up to date as the code changes; rebuild only when this folder changes.
set -e
cd "$(dirname "$0")"
ROOT="$(cd .. && pwd)"
APP="$ROOT/Photo Studio.app"
BUILD="$(pwd)/build"
VERSION="$(git -C "$ROOT" log -1 --format=%cd --date=format:%Y.%m.%d 2>/dev/null || echo 1.0)"

rm -rf "$BUILD" && mkdir -p "$BUILD"

# 1. The program.
swiftc -O -o "$BUILD/Photo Studio" PhotoStudio.swift \
  -framework AppKit -framework WebKit -target arm64-apple-macos14 2>&1 | grep -v "^$" || true
[ -x "$BUILD/Photo Studio" ] || { echo "Build failed"; exit 1; }

# 2. The icon (drawn by make_icon.py, then packed by iconutil).
/usr/bin/python3 make_icon.py "$BUILD/AppIcon.iconset"
iconutil -c icns "$BUILD/AppIcon.iconset" -o "$BUILD/AppIcon.icns"

# 3. The bundle.
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp "$BUILD/Photo Studio" "$APP/Contents/MacOS/"
cp "$BUILD/AppIcon.icns" "$APP/Contents/Resources/"
sed "s/__VERSION__/$VERSION/" Info.plist > "$APP/Contents/Info.plist"

# 4. Sign for this Mac (ad hoc). Sharing it with others needs a Developer ID
#    signature and notarization (see README).
codesign --force --sign - "$APP"
echo "Built $APP ($VERSION)"
