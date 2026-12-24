#!/bin/bash
# Creates the app's private Python environment with google-colab-cli.
# Usage: setup-engine.sh   (COLABKEEPER_VENV overrides the target folder)
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
venv="${COLABKEEPER_VENV:-$HOME/Library/Application Support/ColabKeeper/venv}"
req="$here/requirements.txt"

pick_python() {
    local candidates=(
        /opt/homebrew/bin/python3.14 /opt/homebrew/bin/python3.13 /opt/homebrew/bin/python3.12
        /opt/homebrew/bin/python3 /usr/local/bin/python3.14 /usr/local/bin/python3.13
        /usr/local/bin/python3.12 /usr/local/bin/python3
        /Library/Frameworks/Python.framework/Versions/Current/bin/python3
    )
    local found
    found="$(command -v python3 2>/dev/null || true)"
    [[ -n "$found" ]] && candidates+=("$found")
    for py in "${candidates[@]}"; do
        if [[ -x "$py" ]] && "$py" -c 'import sys; raise SystemExit(0 if sys.version_info >= (3, 12) else 1)' 2>/dev/null; then
            echo "$py"
            return 0
        fi
    done
    return 1
}

if ! py="$(pick_python)"; then
    echo "没有找到 Python 3.12 或更高版本。可以先安装：brew install python@3.13" >&2
    exit 3
fi
echo "使用 Python：$py（$("$py" --version)）"
mkdir -p "$(dirname "$venv")"
rm -rf "$venv"
"$py" -m venv "$venv"
echo "正在安装 google-colab-cli 及依赖…"
"$venv/bin/python" -m pip install --disable-pip-version-check --no-input -q --upgrade pip
"$venv/bin/python" -m pip install --disable-pip-version-check --no-input -r "$req"
"$venv/bin/python" -c 'import colab_cli, jupyter_kernel_client, importlib.metadata as m; print("google-colab-cli", m.version("google-colab-cli"))'
echo "运行环境已就绪：$venv"
