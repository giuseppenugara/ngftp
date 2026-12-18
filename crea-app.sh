#!/bin/bash
# Ricostruisce Ngftp.app da server.py, static/ e mac/main.swift. Da rilanciare dopo ogni modifica al codice.
set -euo pipefail
cd "$(dirname "$0")"
APP="Ngftp.app"
rm -rf "$APP"
mkdir -p "$APP/Contents/MacOS" "$APP/Contents/Resources/app/static"

cp server.py "$APP/Contents/Resources/app/"
cp static/index.html "$APP/Contents/Resources/app/static/"

# icona
# PNG con sfondo trasparente (qlmanage invece riempirebbe di bianco i bordi)
xcrun swift risorse/svg2png.swift risorse/icona.svg risorse/icona.svg.png
if [ -f risorse/icona.svg.png ]; then
  SET="$(mktemp -d)/Ngftp.iconset"; mkdir -p "$SET"
  for s in 16 32 128 256 512; do
    sips -z $s $s risorse/icona.svg.png --out "$SET/icon_${s}x${s}.png" >/dev/null
    sips -z $((s*2)) $((s*2)) risorse/icona.svg.png --out "$SET/icon_${s}x${s}@2x.png" >/dev/null
  done
  iconutil -c icns "$SET" -o "$APP/Contents/Resources/Ngftp.icns"
fi

cat > "$APP/Contents/Info.plist" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleName</key><string>Ngftp</string>
  <key>CFBundleDisplayName</key><string>Ngftp</string>
  <key>CFBundleIdentifier</key><string>it.nglab.ngftp</string>
  <key>CFBundleVersion</key><string>1.3</string>
  <key>CFBundleShortVersionString</key><string>1.3</string>
  <key>CFBundlePackageType</key><string>APPL</string>
  <key>CFBundleExecutable</key><string>Ngftp</string>
  <key>CFBundleIconFile</key><string>Ngftp</string>
  <key>LSMinimumSystemVersion</key><string>12.0</string>
  <key>NSHumanReadableCopyright</key><string>NgLab</string>
  <key>NSHighResolutionCapable</key><true/>
</dict>
</plist>
EOF

# finestra nativa (Swift + WebKit): icona nel Dock, ⌘Q, niente browser
xcrun swiftc -O -o "$APP/Contents/MacOS/Ngftp" mac/main.swift -framework Cocoa -framework WebKit
# -o runtime: impedisce ad altri programmi di inserire codice nell'app per leggere le password
codesign --force --options runtime --sign - "$APP"
codesign --verify --strict "$APP"
echo "Creata $(pwd)/$APP"
