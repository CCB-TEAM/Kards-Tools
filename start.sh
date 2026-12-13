#!/usr/bin/env bash
set -euo pipefail

cd "$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "=================================================="
echo "  KARDS Tools 一键环境检查与启动脚本 (Linux / Android)"
echo "=================================================="
echo

if [ ! -f "web/dist/index.html" ]; then
    echo "[警告] 未找到前端构建产物 web/dist/index.html，WebUI 可能无法打开。"
fi

if [ -f "bin/kards-afk-engine" ]; then
    chmod +x "bin/kards-afk-engine" || true
else
    echo "[警告] 未找到挂机引擎 bin/kards-afk-engine，人机挂机功能将不可用。"
fi

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"

EXTRA_ARGS=()
if [ -z "${DISPLAY:-}" ] && [ -z "${WAYLAND_DISPLAY:-}" ]; then
    EXTRA_ARGS+=(--no-browser)
fi

if command -v uv >/dev/null 2>&1; then
    echo "[1/2] 检测到 uv，正在检查/安装 Python 与依赖环境..."
    uv sync
    echo "[2/2] 正在启动 kards-tools..."
    exec uv run --no-sync kards-tools "${EXTRA_ARGS[@]}"
fi

echo "[提示] 未检测到 uv，正在检查系统 python3 (>= 3.11)..."
if command -v python3 >/dev/null 2>&1 && python3 -c "import sys; raise SystemExit(0 if sys.version_info >= (3, 11) else 1)" >/dev/null 2>&1; then
    echo "[1/2] 检测到 Python 3.11+，正在准备虚拟环境并安装依赖..."
    if [ ! -x ".venv/bin/python" ]; then
        python3 -m venv .venv
    fi
    .venv/bin/python -m pip install -e .
    echo "[2/2] 正在启动 kards-tools..."
    exec .venv/bin/python -m kards_tools.cli "${EXTRA_ARGS[@]}"
fi

echo "[提示] 未检测到 uv 或 Python 3.11+，正在尝试自动安装 uv..."
if command -v curl >/dev/null 2>&1; then
    curl -LsSf https://astral.sh/uv/install.sh | sh
elif command -v wget >/dev/null 2>&1; then
    wget -qO- https://astral.sh/uv/install.sh | sh
else
    echo "[错误] 未找到 curl 或 wget，请手动安装 uv (https://docs.astral.sh/uv/) 或 Python 3.11+。"
    exit 1
fi

export PATH="$HOME/.local/bin:$HOME/.cargo/bin:$PATH"
if ! command -v uv >/dev/null 2>&1; then
    echo "[错误] 自动安装 uv 失败，请手动安装 uv 或 Python 3.11+ 后重试。"
    exit 1
fi

echo "[1/2] 正在通过 uv 安装 Python 3.11 与项目依赖..."
uv sync
echo "[2/2] 正在启动 kards-tools..."
exec uv run --no-sync kards-tools "${EXTRA_ARGS[@]}"
