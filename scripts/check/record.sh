#!/usr/bin/env bash
# docs: docs/命令参考/check-record.md
# 采集前硬件与配置联合验收（纯运行时只读检查）。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
need_venv
[[ -x "$REPO/.venv/bin/piper-suite" ]] || die "未找到 $REPO/.venv/bin/piper-suite（先执行 uv sync）"

case "${1:-}" in
    -h | --help)
        echo "用法：scripts/check/record.sh [--machine <machine.toml>]"
        exit 0
        ;;
esac

env -u PYTHONPATH "$REPO/.venv/bin/piper-suite" check config "$@"
env -u PYTHONPATH "$REPO/.venv/bin/piper-suite" check can
env -u PYTHONPATH "$REPO/.venv/bin/piper-suite" check camera "$@"
