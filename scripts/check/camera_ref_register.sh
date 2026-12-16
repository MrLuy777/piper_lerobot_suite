#!/usr/bin/env bash
# docs: docs/命令参考/camera-register-ref.md
# 固定外部相机基准：统一转发至 piper-suite camera register-ref。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite camera register-ref "$@"
