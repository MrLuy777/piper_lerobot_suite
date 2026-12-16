#!/usr/bin/env bash
# docs: docs/命令参考/run-relabel.md
# 创建数据集副本并改写自然语言 task：统一转发至 piper-suite data relabel。
set -euo pipefail
REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"
run_suite data relabel "$@"
