#!/usr/bin/env bash
# docs: docs/命令参考/run-eval-offline.md
# 离线评估：统一转发至 piper-suite eval-offline。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite eval-offline "$@"
