#!/usr/bin/env bash
# docs: docs/命令参考/run-promote.md
# 校验并归档：统一转发至 piper-suite data promote。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite data promote "$@"
