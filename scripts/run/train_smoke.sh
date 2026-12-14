#!/usr/bin/env bash
# docs: docs/命令参考/run-train-smoke.md
# 训练烟测：统一转发至 piper-suite train-smoke（默认 --steps 20 --device cpu）。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite train-smoke "$@"
