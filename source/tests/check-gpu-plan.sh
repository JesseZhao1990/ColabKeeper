#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")/.."
export MACOSX_DEPLOYMENT_TARGET=14.0
testdir="$(mktemp -d)"
trap 'rm -rf "$testdir"' EXIT
app="$testdir/Smoke.app/Contents"
mkdir -p "$app/MacOS" "$app/Resources"
sources=()
for file in mac/*.swift; do
    if [[ "$file" != mac/Main.swift ]]; then sources+=("$file"); fi
done
/usr/bin/python3 scripts/package_engine.py "$app/Resources/engine.pyz"
swiftc -swift-version 5 -warnings-as-errors -parse-as-library "${sources[@]}" tests/GPUPlanSmoke.swift \
    -o "$app/MacOS/Smoke" -framework AppKit -framework SwiftUI -framework Charts \
    -framework ServiceManagement -framework UserNotifications
"$app/MacOS/Smoke" "$@"
