#!/usr/bin/env bash
# docs: docs/命令参考/check-probe.md
# 冒烟探针检查：统一转发至 piper-suite check probe。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite check probe "$@"
