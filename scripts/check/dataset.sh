#!/usr/bin/env bash
# docs: docs/命令参考/check-dataset.md
# 数据集完整性校验：统一转发至 piper-suite check dataset。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite check dataset "$@"
