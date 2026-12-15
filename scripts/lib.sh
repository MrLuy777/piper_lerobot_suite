#!/usr/bin/env bash
# docs: docs/命令参考/lib.md
# 公共库：仓库根、环境隔离检查、统一转发到 piper-suite CLI。
# 设计：仅包含轻量 shell 辅助，不含配置解析或业务逻辑。
# 注意：activate.sh 会 source 本文件到交互式终端，不能在此设置 `set -euo pipefail`
# （各独立可执行脚本已在自身顶部声明 `set -euo pipefail`）。

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)

say() {
    printf '[piper] %s\n' "$*"
}

die() {
    printf '[错误] %s\n' "$1" >&2
    exit 1
}

need_uv() {
    command -v uv >/dev/null 2>&1 || die "未找到 uv 命令"
}

need_venv() {
    [[ -d "$REPO/.venv" ]] || die "未找到 $REPO/.venv"
    [[ -x "$REPO/.venv/bin/python" ]] || die "$REPO/.venv 不完整（缺少 bin/python）"
}

run_suite() {
    need_venv
    [[ -x "$REPO/.venv/bin/piper-suite" ]] || die "未找到 $REPO/.venv/bin/piper-suite（先执行 uv sync）"
    exec env -u PYTHONPATH "$REPO/.venv/bin/piper-suite" "$@"
}

if [[ "${BASH_SOURCE[0]}" == "$0" ]]; then
    printf '[提示] scripts/lib.sh 由 scripts/*.sh source，不单独执行。\n' >&2
    exit 1
fi
