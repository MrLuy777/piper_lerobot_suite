#!/usr/bin/env bash
# docs: docs/命令参考/run-replay.md
# 轨迹回放：统一转发至 piper-suite replay。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite replay "$@"
