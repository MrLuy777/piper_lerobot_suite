#!/usr/bin/env bash
# docs: docs/命令参考/check-state.md
# 从臂状态只读自检：统一转发至 piper-suite check state。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite check state "$@"
