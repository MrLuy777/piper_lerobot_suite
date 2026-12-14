#!/usr/bin/env bash
# docs: docs/命令参考/run-merge.md
# 多数据集合并：统一转发至 piper-suite data merge。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite data merge "$@"
