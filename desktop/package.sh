#!/bin/zsh
# Builds the shareable Photo Studio: a self-contained app (its own Python,
# libraries, engine, Swift tools and Core ML models) and a .dmg to share.
#   desktop/package.sh
# Output: desktop/dist/Photo Studio.app and desktop/dist/Photo Studio.dmg.
# (desktop/build.sh is the quick developer build that runs the repo's code.)
#
# Downloads once into desktop/vendor/, each checked against its published
# SHA-256: Python from python-build-standalone, and the libraries in
# requirements.lock from PyPI.
set -e
cd "$(dirname "$0")"
HERE="$(pwd)"
ROOT="$(cd .. && pwd)"
ENGINE_SRC="$ROOT/app"
VENDOR="$HERE/vendor"
DIST="$HERE/dist"
APP="$DIST/Photo Studio.app"
RES="$APP/Contents/Resources"
VERSION="$(git -C "$ROOT" log -1 --format=%cd --date=format:%Y.%m.%d)"

PY_TAG=20261009
PY_FILE="cpython-3.12.15+${PY_TAG}-aarch64-apple-darwin-install_only.tar.gz"
PY_SHA=83dcb04777c798bd95f3687acf9ae84b09860272ee6bdfb05be8bcf9447f75b8
PY_URL="https://github.com/astral-sh/python-build-standalone/releases/download/${PY_TAG}/${PY_FILE//+/%2B}"

# 1. Python and libraries (once).
mkdir -p "$VENDOR"
if [ ! -x "$VENDOR/python/bin/python3" ]; then
  echo "Downloading Python ($PY_FILE)…"
  curl -fL --progress-bar -o "$VENDOR/python.tar.gz" "$PY_URL"
  echo "$PY_SHA  $VENDOR/python.tar.gz" | shasum -a 256 -c - >/dev/null || { echo "Python download didn't match its checksum"; rm -f "$VENDOR/python.tar.gz"; exit 1; }
  tar -xzf "$VENDOR/python.tar.gz" -C "$VENDOR"   # makes vendor/python
  rm "$VENDOR/python.tar.gz"
  echo "Installing libraries (requirements.lock)…"
  "$VENDOR/python/bin/python3" -m pip install --quiet --no-cache-dir --only-binary=:all: --require-hashes -r requirements.lock
fi

# 2. The app shell (same program as the developer build, plus the bundle's contents).
rm -rf "$DIST" && mkdir -p "$APP/Contents/MacOS" "$RES"
swiftc -O -o "$APP/Contents/MacOS/Photo Studio" PhotoStudio.swift -framework AppKit -framework WebKit -target arm64-apple-macos14
mkdir -p "$DIST/icon" && /usr/bin/python3 make_icon.py "$DIST/icon/AppIcon.iconset" && iconutil -c icns "$DIST/icon/AppIcon.iconset" -o "$RES/AppIcon.icns" && rm -rf "$DIST/icon"
sed "s/__VERSION__/$VERSION/" Info.plist > "$APP/Contents/Info.plist"

# 3. Python, trimmed of what the engine never uses.
cp -R "$VENDOR/python" "$RES/python"
PYLIB="$RES/python/lib/python3.12"
rm -rf "$PYLIB/test" "$PYLIB/idlelib" "$PYLIB/tkinter" "$PYLIB/turtledemo" "$PYLIB/ensurepip" \
       "$RES/python/lib/tcl"* "$RES/python/lib/tk"* "$RES/python/lib/itcl"* "$RES/python/share"
find "$RES/python" -name "__pycache__" -type d -prune -exec rm -rf {} +
find "$RES/python" -path "*/site-packages/*/tests" -type d -prune -exec rm -rf {} +

# 4. The engine: code, page, Swift tools (built fresh) and the two built-in models.
E="$RES/engine"
mkdir -p "$E/bin" "$E/models"
cp "$ENGINE_SRC"/*.py "$E/" && cp "$HERE/fine-edges.lock" "$E/"
# The React pages are built first (app/web/dist); their sources stay out of the app.
(cd "$ROOT" && npm ci --silent && npm run build --silent)
cp -R "$ENGINE_SRC/web" "$E/web" && rm -rf "$E/web/react"
for t in vision-mask eyes faces segments landmarks depth scene horizon; do
  swiftc -O "$ENGINE_SRC/swift/$t.swift" -o "$E/bin/$t" -target arm64-apple-macos14
done
swiftc -O -parse-as-library "$ENGINE_SRC/swift/aesthetics.swift" -o "$E/bin/aesthetics" -target arm64-apple-macos26
for m in DepthAnythingV2SmallF16 DETRResnet50SemanticSegmentationF16INT8; do
  [ -d "$ENGINE_SRC/models/$m.mlmodelc" ] || { echo "Missing compiled model $m.mlmodelc (run Photo Studio once from the repo)"; exit 1; }
  cp -R "$ENGINE_SRC/models/$m.mlmodelc" "$E/models/"
done
# Precompile the engine (the bundle must not change once signed).
"$RES/python/bin/python3" -m compileall -q "$E" "$PYLIB"

# The notices, with each licence in full: in the app (Help › Third-Party Notices) and the dmg.
SP="$RES/python/lib/python3.12/site-packages"
{ cat NOTICES.txt
  for l in "Apache License 2.0:licenses/Apache-2.0.txt" "Python:$RES/python/lib/python3.12/LICENSE.txt" \
           "NumPy:$SP/numpy-2.0.2.dist-info/LICENSE.txt" "SciPy:$SP/scipy-1.13.1.dist-info/LICENSE.txt" \
           "Pillow:$SP/pillow-11.2.1.dist-info/licenses/LICENSE" "pip:$(ls "$SP"/pip-*.dist-info/licenses/LICENSE.txt)" \
           "shapemorph:licenses/shapemorph-MIT.txt" \
           "eztheme:licenses/eztheme-MIT.txt" \
           "React and React DOM:licenses/react-MIT.txt" \
           "Inter (SIL Open Font License 1.1):licenses/inter-OFL.txt" \
           "Newsreader (SIL Open Font License 1.1):licenses/newsreader-OFL.txt"; do
    printf '\n\n========== %s ==========\n\n' "${l%%:*}"; cat "${l#*:}"
  done
} > "$RES/NOTICES.txt"

# 5. Sign every binary inside, then the app. Ad hoc by default (no Apple
# Developer account: other Macs need "Open Anyway", see INSTALL.txt). With
# SIGN_ID="Developer ID Application: …" it's signed for real, with the hardened
# runtime; Python gets entitlements.plist (fine edges load libraries downloaded later).
SIGN=(--force --sign -)
[ -n "$SIGN_ID" ] && SIGN=(--force --sign "$SIGN_ID" --options runtime --timestamp)
find "$RES" -type f \( -name "*.so" -o -name "*.dylib" -o -perm +111 \) -print0 | while IFS= read -r -d '' f; do
  file -b "$f" | grep -q "Mach-O" && codesign "${SIGN[@]}" "$f" 2>/dev/null
done
if [ -n "$SIGN_ID" ]; then
  codesign "${SIGN[@]}" --entitlements entitlements.plist "$RES/python/bin/python3.12"
fi
codesign "${SIGN[@]}" "$APP"

# 6. A disk image to share: the app and a shortcut to Applications.
mkdir -p "$DIST/dmg" && cp -R "$APP" "$DIST/dmg/" && ln -s /Applications "$DIST/dmg/Applications"
cp INSTALL.txt "$DIST/dmg/How to install.txt"
cp "$RES/NOTICES.txt" "$DIST/dmg/Third-party notices.txt"
hdiutil create -quiet -volname "Photo Studio" -srcfolder "$DIST/dmg" -ov -format UDZO "$DIST/Photo Studio.dmg"
rm -rf "$DIST/dmg"
# With NOTARY_PROFILE (a `xcrun notarytool store-credentials` name) too, Apple
# checks it and the ticket is attached, so it opens on any Mac without warnings.
if [ -n "$SIGN_ID" ]; then
  codesign --force --sign "$SIGN_ID" --timestamp "$DIST/Photo Studio.dmg"
  if [ -n "$NOTARY_PROFILE" ]; then
    xcrun notarytool submit "$DIST/Photo Studio.dmg" --keychain-profile "$NOTARY_PROFILE" --wait
    xcrun stapler staple "$DIST/Photo Studio.dmg"
  fi
fi
echo "Built $APP ($(du -sh "$APP" | cut -f1)) and $DIST/Photo Studio.dmg ($(du -sh "$DIST/Photo Studio.dmg" | cut -f1)), version $VERSION"
