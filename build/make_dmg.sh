#!/bin/bash
# Builds a drag-to-Applications disk image of the self-contained app.
#
#   build/make_dmg.sh [--out DIR]     (default: build/release)
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$ROOT/build/release"
while [ $# -gt 0 ]; do
  case "$1" in
    --out) OUT="$2"; shift ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac; shift
done
VERSION="$(grep -m1 '^VERSION' "$ROOT/app.py" | cut -d'"' -f2)"
ARCH="$(uname -m | sed 's/arm64/arm64/;s/x86_64/intel/')"
mkdir -p "$OUT"
STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

"$ROOT/build/make_app.sh" --standalone --out "$STAGE" >/dev/null
ln -s /Applications "$STAGE/Applications"
cat > "$STAGE/If macOS blocks the app.txt" <<'T'
Image Converter is not signed with an Apple developer certificate, so macOS asks you to confirm the first time you open it.

1. Drag Image Converter into Applications and open it. If macOS says it can't verify the app, click Done.
2. Open System Settings > Privacy & Security, scroll down, and click "Open Anyway" next to Image Converter. Confirm with your password.

You only need to do this once.

Or, in Terminal:   xattr -dr com.apple.quarantine "/Applications/Image Converter.app"
T

DMG="$OUT/ImageConverter-$VERSION-macos-$ARCH.dmg"
rm -f "$DMG"
hdiutil create -quiet -volname "Image Converter" -srcfolder "$STAGE" -ov -format UDZO "$DMG"
echo "Built $DMG ($(du -h "$DMG" | cut -f1))"
