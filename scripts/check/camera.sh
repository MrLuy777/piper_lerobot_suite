#!/usr/bin/env bash
# docs: docs/命令参考/check-camera.md
# 单从臂纯相机检查：统一转发至 piper-suite check camera。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite check camera "$@"
