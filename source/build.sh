#!/bin/bash
# Builds build/ColabKeeper.app (ad-hoc signed). Needs Xcode command line tools.
set -euo pipefail
cd "$(dirname "$0")"
export MACOSX_DEPLOYMENT_TARGET=14.0
app="$PWD/build/ColabKeeper.app"
contents="$app/Contents"
resources="$contents/Resources"
rm -rf "$app"
mkdir -p "$contents/MacOS" "$resources"
cp mac/Info.plist "$contents/Info.plist"
plutil -lint "$contents/Info.plist" >/dev/null
/usr/bin/python3 scripts/package_engine.py "$resources/engine.pyz"
cp scripts/setup-engine.sh scripts/requirements.txt "$resources/"
chmod +x "$resources/setup-engine.sh"
rm -rf build/AppIcon.iconset
swift scripts/make_icon.swift build/AppIcon.iconset >/dev/null
iconutil -c icns -o "$resources/AppIcon.icns" build/AppIcon.iconset
swiftc -swift-version 5 -warnings-as-errors -O -parse-as-library mac/*.swift \
    -o "$contents/MacOS/ColabKeeper" -framework AppKit -framework SwiftUI -framework Charts \
    -framework ServiceManagement -framework UserNotifications
codesign --force --sign - "$app"
codesign --verify --strict --deep "$app"
echo "$app"
