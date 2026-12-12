#!/usr/bin/env bash
# docs: docs/命令参考/check-state.md
# 只读检查从臂状态：关节/夹爪帧率、时间戳、夹爪模式、关节量程、使能与状态位。
# 设计：ConnectPort(piper_init=False)，不发使能、不回零、不切模式、不改主从角色。
set -euo pipefail

REPO=$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)
# shellcheck disable=SC1091
source "$REPO/scripts/lib.sh"

usage() {
    cat <<EOF
用法：scripts/check/state.sh [--can <名称>] [--wait <秒>] [--joints-only]

选项：
  --can <名称>     CAN 接口，默认 $PIPER_CAN
  --wait <秒>      等待首帧的最长时间，默认 2.0
  --joints-only    只打印当前关节角（度）与夹爪（mm），不判 PASS/FAIL
  -h, --help       显示本帮助并退出

完整说明：docs/命令参考/check-state.md
EOF
}

CAN="$PIPER_CAN"
WAIT="2.0"
JOINTS_ONLY=0

while (($# > 0)); do
    case "$1" in
        -h | --help)
            usage
            exit 0
            ;;
        --can)
            [[ $# -ge 2 ]] || die "--can 需要一个接口名"
            CAN="$2"
            shift 2
            ;;
        --can=*)
            CAN="${1#*=}"
            shift
            ;;
        --wait)
            [[ $# -ge 2 ]] || die "--wait 需要一个秒数"
            WAIT="$2"
            shift 2
            ;;
        --wait=*)
            WAIT="${1#*=}"
            shift
            ;;
        --joints-only)
            JOINTS_ONLY=1
            shift
            ;;
        *)
            die "未知参数：$1"
            ;;
    esac
done

[[ -n "$CAN" ]] || die "CAN 接口名为空"

need_uv
need_venv

ARGS=(--can "$CAN" --wait "$WAIT")
if ((JOINTS_ONLY)); then
    ARGS+=(--joints-only)
fi

uv run --no-sync python "$REPO/scripts/lib/state_check.py" "${ARGS[@]}"
