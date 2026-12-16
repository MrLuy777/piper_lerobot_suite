#!/usr/bin/env bash
# docs: docs/命令参考/run-train-act.md
# SmolVLA 微调训练：统一转发至 piper-suite train。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite train "$@"
