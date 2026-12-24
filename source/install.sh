#!/bin/bash
# Copies ColabKeeper.app to ~/Applications. Never overwrites an existing copy.
set -euo pipefail
cd "$(dirname "$0")"
src="build/ColabKeeper.app"
[[ -d "$src" ]] || ./build.sh
target="$HOME/Applications/ColabKeeper.app"
if [[ -e "$target" || -L "$target" ]]; then
    echo "已存在 $target。要更新的话，先退出算力管家，把旧版移到废纸篓再运行。" >&2
    exit 2
fi
mkdir -p "$HOME/Applications"
ditto "$src" "$target"
codesign --verify --strict --deep "$target"
echo "已安装：$target"
