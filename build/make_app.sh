#!/bin/bash
# Builds "Image Converter.app".
#
#   build/make_app.sh                 developer build on your Desktop (runs from this folder)
#   build/make_app.sh --standalone    self-contained build (engine bundled, no Python needed)
#   build/make_app.sh --out DIR       put the app somewhere other than the Desktop
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$HOME/Desktop"; STANDALONE=0
while [ $# -gt 0 ]; do
  case "$1" in
    --standalone) STANDALONE=1 ;;
    --out) OUT="$2"; shift ;;
    *) echo "Unknown option: $1" >&2; exit 1 ;;
  esac; shift
done
VERSION="$(grep -m1 '^VERSION' "$ROOT/app.py" | cut -d'"' -f2)"
APP="$OUT/Image Converter.app"

cd "$ROOT"
if [ ! -x .venv/bin/python ]; then
  echo "Setting up Python environment…"
  python3 -m venv .venv && .venv/bin/pip install -q -r requirements.txt
fi
[ -f build/AppIcon.icns ] || .venv/bin/python build/make_icon.py build

rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources"
cp build/AppIcon.icns "$APP/Contents/Resources/AppIcon.icns"

cat > "$APP/Contents/Info.plist" <<P
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
<key>CFBundleName</key><string>Image Converter</string>
<key>CFBundleDisplayName</key><string>Image Converter</string>
<key>CFBundleIdentifier</key><string>local.imageconverter</string>
<key>CFBundleExecutable</key><string>ImageConverter</string>
<key>CFBundleIconFile</key><string>AppIcon</string>
<key>CFBundlePackageType</key><string>APPL</string>
<key>CFBundleShortVersionString</key><string>$VERSION</string>
<key>CFBundleVersion</key><string>$VERSION</string>
<key>NSPrincipalClass</key><string>NSApplication</string>
<key>NSHighResolutionCapable</key><true/>
<key>LSMinimumSystemVersion</key><string>11.0</string>
<key>CFBundleDocumentTypes</key><array>
  <dict>
    <key>CFBundleTypeName</key><string>Image</string>
    <key>CFBundleTypeRole</key><string>Viewer</string>
    <key>LSHandlerRank</key><string>Alternate</string>
    <key>LSItemContentTypes</key><array>
      <string>public.image</string><string>public.heic</string><string>public.heif</string>
      <string>public.jpeg</string><string>public.png</string><string>public.tiff</string>
      <string>com.compuserve.gif</string><string>com.microsoft.bmp</string><string>org.webmproject.webp</string>
      <string>public.folder</string>
    </array>
  </dict>
</array>
</dict></plist>
P

if [ "$STANDALONE" = 1 ]; then
  echo "Bundling the conversion engine…"
  .venv/bin/pip install -q pyinstaller
  rm -rf build/dist "$ROOT/build/.pyi"
  .venv/bin/pyinstaller --noconfirm --clean --onedir --name imgconv-server \
    --add-data "$ROOT/ui:ui" --collect-all pillow_heif \
    --distpath build/dist --workpath build/.pyi --specpath build/.pyi app.py >/dev/null 2>&1
  rm -rf build/.pyi
  cp -R build/dist/imgconv-server "$APP/Contents/Resources/server"
else
  echo "$ROOT" > "$APP/Contents/Resources/root.txt"
fi

echo "Compiling the app…"
swiftc -O -o "$APP/Contents/MacOS/ImageConverter" build/main.swift
codesign --force --deep -s - "$APP" >/dev/null 2>&1 || true
touch "$APP"
echo "Built $APP ($([ "$STANDALONE" = 1 ] && echo standalone || echo developer) build, v$VERSION)"
