#!/usr/bin/env bash
# docs: docs/命令参考/run-infer.md
# 实机推理：统一转发至 piper-suite infer。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite infer "$@"
