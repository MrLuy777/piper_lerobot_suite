#!/usr/bin/env bash
# docs: docs/命令参考/run-pose.md
# 姿态管理：统一转发至 piper-suite pose（需指定 show|goto|release|hold）。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite pose "$@"
